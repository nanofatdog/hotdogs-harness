"""Shell tool: terminal execution (foreground + background) and process
management — terminal(background)/process parity."""
import json
import os
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path

from ..tools import Tool

_procs = {}  # pid -> {cmd, start, log, done, exit}
_procs_lock = threading.Lock()
_DONE_CAP = 100


def _evict_locked():
    """Keep the registry bounded: drop the oldest finished entries."""
    done = sorted(((p, v) for p, v in _procs.items() if v["done"]),
                  key=lambda kv: kv[1]["start"])
    for p, _ in done[max(0, len(done) - _DONE_CAP):]:
        del _procs[p]


def _terminal(ctx, command, timeout=120, background=False, cwd=None):
    command = str(command).strip()
    if not command:
        return "ERROR: empty command"
    try:
        timeout = max(1, min(int(timeout), 1800))
    except (TypeError, ValueError):
        timeout = 120
    cwd = str(Path(cwd).expanduser().resolve()) if cwd else str(ctx.cwd())

    if background:
        pdir = ctx.home / "processes"
        try:
            pdir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return f"ERROR: cannot create processes dir: {e}"
        log = pdir / f"{int(time.time())}_{uuid.uuid4().hex[:6]}.log"
        try:
            f = open(log, "wb")
        except OSError as e:
            return f"ERROR: cannot open log file: {e}"
        try:
            p = subprocess.Popen(command, shell=True, stdout=f, stderr=subprocess.STDOUT,
                                 cwd=cwd, start_new_session=True)
        except Exception as e:
            f.close()
            return f"ERROR: {type(e).__name__}: {e}"
        f.close()
        with _procs_lock:
            _procs[p.pid] = {"cmd": command, "start": time.time(),
                             "log": str(log), "done": False, "exit": None}
            _evict_locked()

        def _watch(pid=p.pid, proc=p):
            code = proc.wait()
            with _procs_lock:
                if pid in _procs:
                    _procs[pid]["done"] = True
                    _procs[pid]["exit"] = code

        threading.Thread(target=_watch, daemon=True).start()
        return (f"started pid={p.pid} (background) log={log} — "
                f"check with processes action=poll pid={p.pid}")

    try:
        r = subprocess.run(command, shell=True, capture_output=True, text=True,
                           timeout=timeout, cwd=cwd)
    except subprocess.TimeoutExpired:
        return f"ERROR: command timed out after {timeout}s"
    except Exception as e:
        return f"ERROR: {type(e).__name__}: {e}"
    out = (r.stdout or "")[:12000]
    err = (r.stderr or "")[:4000]
    parts = [f"exit={r.returncode} (cwd={ctx.workdir})"]
    if out.strip():
        parts.append("--- stdout ---\n" + out)
    if err.strip():
        parts.append("--- stderr ---\n" + err)
    if not out.strip() and not err.strip():
        parts.append("(no output)")
    return "\n".join(parts)


def _processes(ctx, action="list", pid=None, tail=2000):
    action = str(action).strip().lower()
    if action not in ("list", "poll", "kill"):
        return "ERROR: action must be list, poll or kill"
    with _procs_lock:
        if action == "list":
            rows = [{"pid": p, "cmd": v["cmd"][:120],
                     "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v["start"])),
                     "done": v["done"], "exit": v["exit"]}
                    for p, v in sorted(_procs.items(), key=lambda kv: -kv[1]["start"])]
            return json.dumps({"background_processes": rows}, ensure_ascii=False)
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return "ERROR: pid must be an integer"
        v = _procs.get(pid)
        if not v:
            return f"ERROR: unknown pid {pid} (never started here, or evicted)"
        if action == "poll":
            try:
                n = max(1, min(int(tail), 20000))
            except (TypeError, ValueError):
                n = 2000
            try:
                out = Path(v["log"]).read_text(encoding="utf-8", errors="replace")[-n:]
            except OSError as e:
                out = f"(log unreadable: {e})"
            return (f"pid={pid} done={v['done']} exit={v['exit']} log={v['log']}\n"
                    f"--- output (tail) ---\n{out}")
        if action == "kill":
            if v["done"]:
                return f"pid={pid} already finished (exit={v['exit']})"
            try:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
                return f"sent SIGTERM to pid={pid} (whole process group)"
            except (ProcessLookupError, PermissionError):
                try:
                    os.kill(pid, signal.SIGTERM)
                    return f"sent SIGTERM to pid={pid}"
                except Exception as e:
                    return f"ERROR: kill failed: {e}"
            except Exception as e:
                return f"ERROR: kill failed: {e}"
    return "ERROR: action must be list, poll or kill"


def setup(ctx):
    ctx.tools.register(Tool(
        name="terminal",
        description=("Run a shell command; returns stdout/stderr/exit code. cwd defaults to "
                     "the session's workspace folder. background=true detaches it (returns pid + log "
                     "file) — then manage it with the `processes` tool."),
        parameters={"type": "object", "properties": {
            "command": {"type": "string", "description": "shell command to run"},
            "timeout": {"type": "integer",
                        "description": "seconds before kill, foreground only (default 120, max 1800)"},
            "background": {"type": "boolean",
                           "description": "detach and return immediately (default false)"},
            "cwd": {"type": "string",
                    "description": "working directory override (default: the session's workspace cwd)"},
        }, "required": ["command"]},
        func=_terminal, plugin="shell",
    ))
    ctx.tools.register(Tool(
        name="processes",
        description=("Manage background processes started via terminal background=true: "
                     "list (all), poll (status + output tail, needs pid), kill (SIGTERM to the "
                     "process group, needs pid)."),
        parameters={"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "poll", "kill"]},
            "pid": {"type": "integer", "description": "target pid (poll/kill)"},
            "tail": {"type": "integer", "description": "poll: output tail chars (default 2000)"},
        }, "required": ["action"]},
        func=_processes, readonly=False, plugin="shell",
    ))
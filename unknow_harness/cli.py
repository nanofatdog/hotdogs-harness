"""ukh CLI: profiles, modes, chat, run/headless, web, sdk, sessions, config.

dsh-style usage:
  hh --profile work web --port 8090     # profile-aware launcher
  hh --mode minimal run -q "..."        # operating mode override
  hh headless "what changed?"           # one-shot (dsh headless style)
  hh sdk                                # JSON-RPC 2.0 over stdio
  hh sessions list|fork|rename|delete   # session management
  hh config dump                        # effective config as TOML
"""
import argparse
import json
import sys
import time

from . import __version__
from .config import REPO_ROOT, load_config
from .context import Context


def build_context(args):
    cfg = load_config(getattr(args, "home", None),
                      getattr(args, "profile", None))
    if getattr(args, "model", None):
        cfg.set("provider", "model", args.model)
    if getattr(args, "base_url", None):
        cfg.set("provider", "base_url", args.base_url)
    if getattr(args, "api_key", None):
        cfg.set("provider", "api_key", args.api_key)
    if getattr(args, "workdir", None):
        cfg.set("agent", "workdir", args.workdir)
    if getattr(args, "mode", None):
        cfg.set("agent", "mode", args.mode)
    ctx = Context(cfg)
    ctx._quiet = bool(getattr(args, "quiet", False))
    ctx.load_all()
    return ctx


def _preview(args, width=90):
    try:
        s = json.dumps(args, ensure_ascii=False)
    except Exception:
        s = str(args)
    return s if len(s) <= width else s[:width] + "…"


def cmd_chat(args):
    ctx = build_context(args)
    if not ctx.service("llm"):
        print("ERROR: no LLM configured — set [provider] base_url/model "
              "in config.toml", file=sys.stderr)
        return 2
    from .agent import Agent
    store = ctx.store
    session = None
    if getattr(args, "resume", None):
        session = store.open(args.resume)
        if not session:
            print(f"ERROR: session not found: {args.resume}", file=sys.stderr)
            return 2
    elif getattr(args, "continue", False):
        sid = store.latest()
        session = store.open(sid) if sid else None
    if session is None:
        session = store.create()
    profile_note = f"  profile={ctx.config.profile}" if ctx.config.profile else ""
    print(f"● unknow-harness {__version__}  "
          f"model={ctx.config.get('provider', 'model')}  session={session.id}"
          f"{profile_note}")
    print(f"  tools: {', '.join(ctx.tools.names())}")
    print("  commands: /new  /sessions  /resume <id>  /rename <title>  "
          "/skills  /exit")
    try:
        import readline  # arrow-key history + line editing
    except ImportError:
        pass
    agent = Agent(ctx, session)
    while True:
        try:
            line = input("\n❯ ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line.startswith("/"):
            cmd, _, rest = line.partition(" ")
            rest = rest.strip()
            if cmd in ("/exit", "/quit", "/q"):
                break
            elif cmd == "/new":
                session = store.create()
                agent = Agent(ctx, session)
                print(f"new session: {session.id}")
            elif cmd == "/sessions":
                for s in store.list():
                    print(f"  {s['id']}  {s['title'][:60]}")
            elif cmd == "/resume":
                if not rest:
                    print("usage: /resume <session-id>")
                    continue
                s = store.open(rest)
                if not s:
                    print(f"session not found: {rest}")
                    continue
                session = s
                agent = Agent(ctx, session)
                print(f"resumed: {session.id}")
            elif cmd == "/rename":
                if not rest:
                    print("usage: /rename <title>")
                    continue
                if store.set_title(session.id, rest):
                    print(f"renamed: {session.id} -> {rest}")
                else:
                    print(f"session not found: {session.id}")
            elif cmd == "/skills":
                svc = ctx.service("skills")
                if svc and svc.index:
                    for n in sorted(svc.index):
                        print(f"  {n}: {svc.index[n]['description']}")
                else:
                    print("  (no skills)")
            else:
                print("commands: /new /sessions /resume <id> /rename <title> "
                      "/skills /exit")
            continue
        try:
            think_shown = False
            for ev in agent.run(line):
                t = ev["type"]
                if t == "assistant/chunk":
                    sys.stdout.write(ev["text"])
                    sys.stdout.flush()
                elif t == "assistant/reasoning_delta":
                    if not think_shown:
                        print("\x1b[2m💭 thinking:\x1b[0m",
                              end="", file=sys.stderr, flush=True)
                        think_shown = True
                    sys.stderr.write(ev.get("text", ""))
                    sys.stderr.flush()
                elif t == "assistant/reasoning":
                    if think_shown and (ev.get("content") or ""):
                        print("\x1b[0m", end="", file=sys.stderr, flush=True)
                        think_shown = False
                elif t == "tool/call":
                    print()
                    for c in ev.get("calls", []):
                        print(f"⚙ {c['name']} {_preview(c.get('args', {}))}")
                elif t == "tool/result":
                    text = (ev.get("content") or "").strip().replace("\n", " ")
                    print(f"  ↳ {text[:160]}")
                elif t == "assistant/message":
                    if think_shown:
                        print("\x1b[0m", end="", file=sys.stderr, flush=True)
                        think_shown = False
                    if ev.get("content"):
                        pass  # chunks already streamed to stdout
                elif t == "turn/error":
                    print(f"\nERROR: {ev.get('error')}")
                elif t == "turn/end":
                    if ev.get("reason") == "max_steps":
                        print(f"\n(reached max steps: "
                              f"{ctx.config.get('agent', 'max_steps')})")
        except KeyboardInterrupt:
            print("\n(interrupted — sending cancel)")
            store.cancel(session.id)
        print()
    return 0


def cmd_run(args):
    ctx = build_context(args)
    if not ctx.service("llm"):
        print("ERROR: no LLM configured", file=sys.stderr)
        return 2
    query = args.query or getattr(args, "query_pos", None)
    if isinstance(query, list):          # headless positional args
        query = " ".join(query).strip()
    if not query:
        print("ERROR: no query — hh run -q \"...\"", file=sys.stderr)
        return 2
    from .agent import Agent
    session = ctx.store.create()
    agent = Agent(ctx, session)
    final = None
    err = None
    for ev in agent.run(query):
        t = ev["type"]
        if t == "assistant/reasoning":
            rc = ev.get("content") or ""
            if rc:
                print(f"💭 model reasoned {len(rc)} chars", file=sys.stderr)
        elif t == "tool/call":
            for c in ev.get("calls", []):
                print(f"⚙ {c['name']} {_preview(c.get('args', {}))}",
                      file=sys.stderr)
        elif t == "tool/result":
            text = (ev.get("content") or "").strip().replace("\n", " ")
            print(f"  ↳ {text[:120]}", file=sys.stderr)
        elif t == "assistant/message":
            if ev.get("content"):
                final = ev["content"]
        elif t == "turn/error":
            err = ev.get("error")
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(final or "(no final message)")
    print(f"[session {session.id}]", file=sys.stderr)
    return 0


def cmd_web(args):
    ctx = build_context(args)
    svc = ctx.service("webui")
    if svc is None:
        try:
            ctx.load_plugin("webui")
            svc = ctx.service("webui")
        except Exception as e:
            print(f"ERROR: webui plugin failed: {e}", file=sys.stderr)
            return 2
    if svc is None:
        print("ERROR: webui plugin did not register a service", file=sys.stderr)
        return 2
    svc.run(host=args.host, port=args.port, open_browser=not args.no_open)
    return 0


def cmd_sdk(args):
    ctx = build_context(args)
    from .sdk import serve
    serve(ctx)
    return 0


def cmd_sessions(args):
    ctx = build_context(args)
    store = ctx.store
    sub = getattr(args, "sub", None) or "list"
    if sub == "list":
        for s in store.list():
            stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(s["updated"]))
            print(f"{s['id']}  {stamp}  {s['title']}")
        return 0
    if sub == "fork":
        s = store.fork(args.id, getattr(args, "at", None))
        print(s.id if s else f"session not found: {args.id}")
        return 0 if s else 2
    if sub == "delete":
        if store.delete(args.id):
            print("deleted")
            return 0
        print(f"cannot delete (missing or busy): {args.id}", file=sys.stderr)
        return 2
    if sub == "rename":
        if store.set_title(args.id, " ".join(args.title)):
            print("renamed")
            return 0
        print(f"session not found: {args.id}", file=sys.stderr)
        return 2
    return 0


def cmd_config(args):
    from .config import dump_toml
    ctx = build_context(args)
    print(dump_toml(ctx.config.data))
    print(f"# plugins loaded: {', '.join(ctx.plugins)}")
    print(f"# tools: {', '.join(ctx.tools.names())}")
    return 0


def cmd_profiles(args):
    base = Path_base(args)
    prof_dir = base / "profiles"
    if not prof_dir.exists():
        print("(no profiles yet — create one with: mkdir -p "
              f"{prof_dir}/<name> and add a config.toml)")
        return 0
    for d in sorted(prof_dir.iterdir()):
        if d.is_dir():
            print(d.name)
    return 0


def Path_base(args):
    import os
    from pathlib import Path
    return Path(getattr(args, "home", None)
                or os.environ.get("HH_HOME") or REPO_ROOT).expanduser().resolve()


def cmd_plugins(args):
    ctx = build_context(args)
    for name in ctx.plugins:
        print(f"plugin: {name}")
    for n in ctx.tools.names():
        t = ctx.tools.get(n)
        tags = []
        if t.readonly:
            tags.append("readonly")
        if not ctx.tools.allowed(n):
            tags.append("DISABLED-by-mode")
        print(f"  tool: {n} ({t.plugin or 'core'})"
              + (f" [{', '.join(tags)}]" if tags else ""))
    return 0


def cmd_skills(args):
    ctx = build_context(args)
    svc = ctx.service("skills")
    if not svc or not svc.index:
        print("(no skills)")
        return 0
    for n in sorted(svc.index):
        print(f"{n}: {svc.index[n]['description']}")
    return 0


def cmd_status(args):
    ctx = build_context(args)
    cfg = ctx.config
    key = cfg.get("provider", "api_key", "") or ""
    masked = (key[:2] + "***") if key else "(none)"
    print(f"unknow-harness {__version__}")
    print(f"home:      {ctx.home}")
    if cfg.profile:
        print(f"profile:   {cfg.profile}")
    print(f"mode:      {cfg.get('agent', 'mode')}")
    print(f"workdir:   {ctx.workdir}")
    print(f"provider:  {cfg.get('provider', 'base_url')}  "
          f"model={cfg.get('provider', 'model')}  key={masked}")
    print(f"plugins:   {', '.join(ctx.plugins)}")
    print(f"tools:     {', '.join(ctx.tools.names())}")
    llm = ctx.service("llm")
    if llm:
        try:
            models = llm.models()
            print("endpoint:  OK — models: "
                  + ", ".join(m.get("id", "?") for m in models[:5]))
        except Exception as e:
            print(f"endpoint:  UNREACHABLE ({e})")
    else:
        print("endpoint:  no llm service")
    return 0


def cmd_doctor(args):
    """rea-style health check (port of dsh-src doctor pattern): typed
    classifications (healthy / config_drift / missing_dependency /
    runtime_failure), scope checks first, informational last."""
    import json as _json
    import socket
    import urllib.request as _ur
    results = []
    def add(status, name, detail):
        results.append((status, name, detail))
    # 1. config + context
    try:
        ctx = build_context(args)
        add("healthy", "config", f"loaded from {ctx.home}"
            + (f" (profile: {ctx.config.profile})" if ctx.config.profile else ""))
    except Exception as e:
        add("config_drift", "config", f"load failed: {e}")
        return _doctor_report(results)
    cfg = ctx.config
    base = (cfg.get("provider", "base_url", "") or "").rstrip("/")
    model = cfg.get("provider", "model", "") or ""
    if base and model:
        add("healthy", "config", f"provider={base}  model={model}")
    else:
        add("config_drift", "config",
            f"provider incomplete (base_url={base or '-'}, model={model or '-'})")
    # 2. provider /health (no auth) — liveness + REAL context window
    ctx_auto = 0
    origin = base[:-3] if base.endswith("/v1") else base
    try:
        req = _ur.Request(origin + "/health", headers={"Accept": "application/json"})
        with _ur.urlopen(req, timeout=5) as r:
            h = _json.loads(r.read().decode())
        ctx_auto = int(h.get("max_context") or 0)
        add("healthy", "provider", f"status={h.get('status')} service={h.get('service')} "
            f"max_context={ctx_auto:,} loaded={h.get('loaded')}")
    except Exception as e:
        add("missing_dependency", "provider", f"unreachable ({origin}/health): {e}")
    # 3. current model present in the listing
    if base and model:
        try:
            req = _ur.Request(base + "/models",
                              headers={"Accept": "application/json",
                                       "Authorization": "Bearer " + (cfg.get("provider", "api_key", "") or "")})
            with _ur.urlopen(req, timeout=5) as r:
                ids = [m.get("id") for m in _json.loads(r.read().decode()).get("data", [])
                       if isinstance(m, dict) and m.get("id")]
            if model in ids:
                add("healthy", "model", f"{model} listed ({len(ids)} models)")
            else:
                add("config_drift", "model",
                    f"{model} NOT in listing (have: {', '.join(ids[:4]) or '-'})")
        except Exception as e:
            add("runtime_failure", "model", f"listing failed: {e}")
    # 4. capacity resolution (auto from /health when unset)
    try:
        cw, mt = cfg.model_capacity()
        src = []
        src.append("ctx=explicit" if cfg.get("agent", "context_window", 0)
                   else (f"ctx=auto({cw:,})" if cw else "ctx=unset"))
        src.append("maxtok=explicit" if cfg.get("agent", "max_tokens", 0)
                   else (f"maxtok=auto({mt:,})" if mt else "maxtok=unset"))
        add("healthy", "capacity", f"context_window={cw:,}  max_tokens={mt:,}  ({', '.join(src)})")
    except Exception as e:
        add("runtime_failure", "capacity", str(e))
    # 5. sessions store
    try:
        n = len(list(ctx.store.dir.iterdir())) if ctx.store.dir.exists() else 0
        add("healthy", "sessions", f"{n} session dirs in {ctx.store.dir}")
    except Exception as e:
        add("runtime_failure", "sessions", str(e))
    # 6. plugins + tools
    try:
        add("healthy", "plugins", f"{len(ctx.plugins)} loaded ({', '.join(ctx.plugins)})")
        add("healthy", "tools", f"{len(ctx.tools.names())} tools registered")
    except Exception as e:
        add("runtime_failure", "plugins", str(e))
    # 7. web server (informational — not a scope check)
    try:
        port = int(cfg.get("web", "port", 39090))
        s = socket.socket(); s.settimeout(1)
        up = s.connect_ex(("127.0.0.1", port)) == 0
        s.close()
        add("healthy" if up else "unknown", "webui",
            f"listening on :{port}" if up else f"not running on :{port} (informational)")
    except Exception:
        pass
    return _doctor_report(results)


def _doctor_report(results):
    icons = {"healthy": " OK ", "unknown": "INFO", "config_drift": "WARN",
             "missing_dependency": "WARN", "runtime_failure": "FAIL"}
    for status, name, detail in results:
        print(f"[{icons.get(status, '????')}] {name:10s} {status:18s} {detail}")
    fails = sum(1 for s, _, _ in results if s == "runtime_failure")
    warns = sum(1 for s, _, _ in results if s in ("config_drift", "missing_dependency"))
    oks = sum(1 for s, _, _ in results if s == "healthy")
    print(f"\ndoctor: {oks} healthy, {warns} warnings, {fails} failures")
    return 1 if fails else 0


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="ukh",
        description="unknow-harness — your own agent harness: "
                    "plugins, tools, sessions, web UI, profiles, modes",
    )
    p.add_argument("--home", help="harness home dir (default: the repo dir)")
    p.add_argument("--profile", help="named profile under <home>/profiles/<name>")
    p.add_argument("--mode", choices=["standard", "minimal", "creative"],
                   help="operating mode")
    p.add_argument("--model", help="override provider model")
    p.add_argument("--base-url", help="override provider base_url")
    p.add_argument("--api-key", help="override provider api key")
    p.add_argument("--workdir", help="working directory for tools")
    p.add_argument("--quiet", action="store_true", help="suppress [ukh] logs")
    sub = p.add_subparsers(dest="cmd")
    chat = sub.add_parser("chat", help="interactive chat (default)")
    chat.add_argument("--continue", dest="continue", action="store_true",
                      help="continue the latest session")
    chat.add_argument("--resume", metavar="ID", help="resume a session by id")
    run = sub.add_parser("run", help="one-shot query")
    run.add_argument("-q", "--query", help="the query")
    run.add_argument("query_pos", nargs="?", default=None,
                     help="the query (positional)")
    headless = sub.add_parser("headless",
                              help="one-shot run (dsh headless style)")
    headless.add_argument("query", nargs="+", help="the query")
    sdk = sub.add_parser("sdk", help="JSON-RPC 2.0 server over stdio")
    web = sub.add_parser("web", help="start the web UI")
    web.add_argument("--host", default=None)
    web.add_argument("--port", type=int, default=None)
    web.add_argument("--no-open", action="store_true",
                     help="don't open a browser")
    sess = sub.add_parser("sessions", help="session management")
    sesssub = sess.add_subparsers(dest="sub")
    sesssub.add_parser("list", help="list sessions")
    fk = sesssub.add_parser("fork", help="fork a session into a new one")
    fk.add_argument("id")
    fk.add_argument("--at", type=int, default=None,
                    help="copy events up to this seq (exclusive)")
    rn = sesssub.add_parser("rename", help="set a session title")
    rn.add_argument("id")
    rn.add_argument("title", nargs="+")
    dl = sesssub.add_parser("delete", help="delete a session")
    dl.add_argument("id")
    cfgcmd = sub.add_parser("config", help="config management")
    cfgcmd.add_argument("sub", nargs="?", default="dump",
                        choices=["dump"], help="dump the effective config")
    sub.add_parser("profiles", help="list profiles")
    sub.add_parser("plugins", help="list plugins and tools")
    sub.add_parser("skills", help="list skills")
    sub.add_parser("status", help="show config + endpoint health")
    sub.add_parser("doctor", help="health check: provider/model/capacity/sessions/plugins (rea-style)")
    args = p.parse_args(argv)
    cmd = args.cmd or "chat"
    if cmd == "chat":
        if not sys.stdin.isatty():
            print("WARNING: stdin is not a TTY — type a message and press "
                  "Enter, or use 'hh run -q'", file=sys.stderr)
        return cmd_chat(args)
    if cmd == "headless":
        # query arrives as a positional list; cmd_run joins it
        return cmd_run(args)
    return {
        "run": cmd_run, "web": cmd_web, "sdk": cmd_sdk,
        "sessions": cmd_sessions, "config": cmd_config,
        "profiles": cmd_profiles, "plugins": cmd_plugins,
        "skills": cmd_skills, "status": cmd_status, "doctor": cmd_doctor,
    }[cmd](args)


if __name__ == "__main__":
    sys.exit(main())
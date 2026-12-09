"""Append-only session log — the single source of truth.

Every durable fact (user/assistant messages, tool calls/results, turn
boundaries) is appended to sessions/<id>/log.jsonl and broadcast to live
listeners (the web UI). Model history is *projected* from the log, so what
the model sees is always reconstructable ("model-visible means logged").
"""
import json
import queue
import shutil
import threading
import time
import uuid
from pathlib import Path

DURABLE = {
    "session/created",
    "user/message",
    "assistant/message",
    "tool/call",
    "tool/result",
    "turn/start",
    "turn/end",
    "turn/error",
    "subagent/start",
    "subagent/end",
    "todo/write",
    "session/forked",
    # dsh principles (v0.5): approvals, plan, goal, compaction, commands
    "approval/asked",
    "approval/decided",
    "approval/policy",
    "plan/mode",
    "goal/set",
    "compaction/start",
    "compaction/summary",
    "compaction/end",
    "command/run",
    # ask-user questions (v0.7.2, dsh tool-ask-user port)
    "ask/pending",
    "ask/answered",
    "ask/timedout",
    # thinking/reasoning (v0.6): durable so the user can reopen what the
    # model thought; assistant/reasoning_delta stays live-only
    "assistant/reasoning",
}


def text_tokens(s):
    """Weighted token estimate: non-ASCII (Thai/CJK) ≈ 1 token/char, ASCII ≈ 1/4.

    chars÷4 badly underestimates Thai (≈1 token/char on many tokenizers) — the
    weighted form errs conservative, which is the safe direction for compaction
    triggers (compact a bit early rather than overflow the context)."""
    if not s:
        return 0
    na = sum(1 for ch in s if ord(ch) > 127)
    return na + (len(s) - na) // 4


class Session:
    def __init__(self, store, sid):
        self.store = store
        self.ctx = store.ctx
        self.id = sid
        self.dir = store.dir / sid
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "log.jsonl"
        self.events = []
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    self.events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        self._seq = max((e.get("seq", -1) for e in self.events), default=-1) + 1
        # real provider token usage from the last response (meta.json — survives restart)
        self.last_usage = None
        try:
            mf = self.dir / "meta.json"
            if mf.exists():
                self.last_usage = (json.loads(mf.read_text(encoding="utf-8")) or {}).get("last_usage")
        except Exception:
            pass

    def set_last_usage(self, usage):
        """Persist the latest provider usage {prompt_tokens, completion_tokens, ...}."""
        self.last_usage = usage or None
        try:
            f = self.dir / "meta.json"
            m = {}
            if f.exists():
                try:
                    m = json.loads(f.read_text(encoding="utf-8")) or {}
                except Exception:
                    m = {}
            m["last_usage"] = self.last_usage
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
            tmp.replace(f)
        except Exception:
            pass

    def set_compaction_cooldown(self, seconds=600):
        """Anti-thrash (summary-failure cooldown): automatic compaction is
        skipped until `seconds` elapse after a failed summarization."""
        try:
            f = self.dir / "meta.json"
            m = {}
            if f.exists():
                try:
                    m = json.loads(f.read_text(encoding="utf-8")) or {}
                except Exception:
                    m = {}
            m["compaction_cooldown_until"] = time.time() + float(seconds)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
            tmp.replace(f)
        except Exception:
            pass

    def emit(self, event, **data):
        """Broadcast a live event; persist it when it is durable."""
        ev = {"seq": self._seq, "ts": time.time(), "type": event, **data}
        self._seq += 1
        self.events.append(ev)
        if event in DURABLE:
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            except OSError as e:
                self.ctx.log(f"session write failed: {e}")
        self.store.broadcast(self.id, ev)
        self.ctx.emit("session/event", **{k: v for k, v in ev.items() if k != "event"})
        return ev

    @property
    def cwd(self):
        """Session working directory (workspace binding); falls back to the global workdir."""
        c = getattr(self, "_cwd", None)
        if c:
            return c
        for ev in self.events:
            if ev.get("type") == "session/created" and ev.get("cwd"):
                c = ev["cwd"]
                break
        if not c:
            c = str(self.ctx.workdir)
        self._cwd = c
        return c

    def estimate_tokens(self):
        """Weighted token estimate of the projected model prompt (no system prompt)."""
        try:
            msgs = self.project_messages()
        except Exception:
            return 0
        n = 0
        for m in msgs:
            c = m.get("content")
            if isinstance(c, str):
                n += text_tokens(c)
            elif isinstance(c, list):
                for part in c:
                    if isinstance(part, dict):
                        n += text_tokens(str(part.get("text", "")))
            n += text_tokens(json.dumps(m.get("tool_calls") or [], ensure_ascii=False))
        return n

    def compaction_state(self):
        """Latest compaction summary event (dsh: summary shadows old seqs)."""
        last = None
        for ev in self.events:
            if ev.get("type") == "compaction/summary" and ev.get("summary"):
                last = ev
        return last

    def project_messages(self):
        """Project the log into OpenAI-style messages for the model.

        Compaction-aware (dsh seam): when a compaction/summary exists, events
        up to its shadowed_upto are replaced by the summary message — the
        model keeps continuity without the shadowed history."""
        msgs = []
        comp = self.compaction_state()
        skip_upto = int(comp.get("shadowed_upto", -1)) if comp else -1
        if comp:
            msgs.append({"role": "user",
                         "content": "[Summary of earlier conversation — compacted]\n"
                                    + comp.get("summary", "")})
        for ev in self.events:
            if isinstance(ev.get("seq"), int) and ev["seq"] <= skip_upto:
                continue
            t = ev.get("type")
            if t == "user/message":
                msgs.append({"role": "user", "content": ev.get("content", "")})
            elif t == "assistant/message":
                m = {"role": "assistant", "content": ev.get("content") or None}
                tcs = ev.get("tool_calls") or []
                if tcs:
                    m["tool_calls"] = [
                        {
                            "id": tc.get("id") or f"call_{i}",
                            "type": "function",
                            "function": {
                                "name": tc.get("name", ""),
                                "arguments": tc.get("arguments") or "{}",
                            },
                        }
                        for i, tc in enumerate(tcs)
                    ]
                msgs.append(m)
            elif t == "tool/result":
                msgs.append({"role": "tool", "tool_call_id": ev.get("id"),
                             "content": ev.get("content", "")})
        # lean-tail pruning: demote OLD oversized tool results to a one-line
        # stub (newest 6 tool results stay whole; threshold 1500 chars) — the full
        # content remains in the log (archive), the projection stays lean.
        tool_idx = [i for i, m in enumerate(msgs) if m["role"] == "tool"]
        for i in (tool_idx[:-6] if len(tool_idx) > 6 else []):
            c = msgs[i].get("content") or ""
            if len(c) > 1500:
                msgs[i]["content"] = "[pruned — full tool result retained in the session log]"
        return _truncate_units(msgs, int(self.ctx.config.get("limits", "max_history_units", 90)))


def _truncate_units(msgs, limit):
    """Keep the last `limit` units. A unit = an assistant message together
    with its tool results, so truncation never orphans a tool result."""
    units = []
    for m in msgs:
        if m["role"] == "assistant" and units:
            units.append([m])
        elif m["role"] == "tool" and units:
            units[-1].append(m)
        else:
            units.append([m])
    if len(units) > limit:
        units = units[-limit:]
    out = []
    for u in units:
        out.extend(u)
    return out


class SessionStore:
    def __init__(self, ctx):
        self.ctx = ctx
        self.dir = ctx.home / "sessions"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._sessions = {}
        self._queues = {}
        self._running = {}
        self._cancel = {}
        # dsh approval seam: request_id -> {event, decision, sid}
        self._approvals = {}
        # dsh ask-user seam (tool-ask-user port): request_id -> {event, answers, sid}
        self._asks = {}

    def create(self, sid=None, cwd=None):
        if sid is None:
            sid = time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        cwd = str(Path(cwd).expanduser().resolve()) if cwd else str(self.ctx.workdir)
        s = Session(self, sid)
        with self._lock:
            self._sessions[sid] = s
        s.emit("session/created", id=sid, workdir=str(self.ctx.workdir), cwd=cwd)
        return s

    def open(self, sid):
        with self._lock:
            if sid in self._sessions:
                return self._sessions[sid]
        if not (self.dir / sid / "log.jsonl").exists():
            return None
        s = Session(self, sid)
        with self._lock:
            self._sessions[sid] = s
        return s

    def latest(self):
        ids = [d.name for d in self.dir.iterdir() if (d / "log.jsonl").exists()] \
            if self.dir.exists() else []
        if not ids:
            return None
        return max(ids, key=lambda i: (self.dir / i / "log.jsonl").stat().st_mtime)

    def list(self):
        out = []
        if not self.dir.exists():
            return out
        for d in self.dir.iterdir():
            lf = d / "log.jsonl"
            if not d.is_dir() or not lf.exists():
                continue
            events = []
            try:
                for line in lf.read_text(encoding="utf-8", errors="replace").splitlines():
                    line = line.strip()
                    if line:
                        try:
                            events.append(json.loads(line))
                        except json.JSONDecodeError:
                            pass
            except OSError:
                continue
            title = ""
            cwd = None
            parent = None
            sub_name = ""
            origin = ""
            depth = 0
            meta_f = d / "meta.json"
            meta = {}
            if meta_f.exists():
                try:
                    meta = json.loads(meta_f.read_text(encoding="utf-8")) or {}
                    title = (meta.get("title") or "").strip()
                    parent = meta.get("parent") or None
                    sub_name = (meta.get("name") or "").strip()
                    origin = (meta.get("origin") or "").strip()
                    try:
                        depth = int(meta.get("depth") or 0)
                    except (TypeError, ValueError):
                        depth = 0
                except Exception:
                    pass
            updated = None
            forked_from = None
            compactions = 0
            last_summary_chars = 0
            shadowed_count = 0
            shadowed_upto = -1
            for ev in events:
                if not cwd and ev.get("type") == "session/created":
                    cwd = ev.get("cwd") or ev.get("workdir")
                if not forked_from and ev.get("type") == "session/forked":
                    forked_from = ev.get("from_session")
                if not title and ev.get("type") == "user/message":
                    title = (ev.get("content") or "").strip().replace("\n", " ")[:70]
                if ev.get("type") == "compaction/summary" and ev.get("summary"):
                    compactions += 1
                    last_summary_chars = len(ev.get("summary") or "")
                    shadowed_count = ev.get("shadowed_count") or 0
                    try:
                        shadowed_upto = int(ev.get("shadowed_upto", -1))
                    except (TypeError, ValueError):
                        shadowed_upto = -1
                if ev.get("ts"):
                    updated = ev["ts"]
            status = "idle"
            if any(a["sid"] == d.name and a["answers"] is None
                   for a in self._asks.values()):
                status = "waiting"
            elif self._running.get(d.name):
                status = "running"
            if not origin:
                origin = "fork" if forked_from else ("subagent" if parent else "")
            out.append({
                "id": d.name,
                "title": title or d.name,
                "updated": updated or lf.stat().st_mtime,
                "n_events": len(events),
                "status": status,
                "cwd": cwd or str(self.ctx.workdir),
                "parent": parent or forked_from,
                "sub_name": sub_name,
                "origin": origin,
                "depth": depth,
                "usage": meta.get("last_usage") or None,
                "compactions": compactions,
                "last_summary_chars": last_summary_chars,
                "shadowed_count": shadowed_count,
                "shadowed_upto": shadowed_upto,
            })
        out.sort(key=lambda x: x["updated"], reverse=True)
        return out

    # -- live broadcast ----------------------------------------------------
    def broadcast(self, sid, ev):
        for q in list(self._queues.get(sid, [])):
            try:
                q.put_nowait(ev)
            except Exception:
                pass

    def has_subscribers(self, sid):
        """True when an interactive answerer (web UI) is listening."""
        return bool(self._queues.get(sid))

    def subscribe(self, sid):
        q = queue.Queue()
        self._queues.setdefault(sid, []).append(q)
        return q

    def unsubscribe(self, sid, q):
        try:
            self._queues.get(sid, []).remove(q)
        except ValueError:
            pass

    # -- run state ----------------------------------------------------------
    def set_running(self, sid, value):
        self._running[sid] = bool(value)

    def running(self, sid):
        return bool(self._running.get(sid))

    def cancel(self, sid):
        self._cancel.setdefault(sid, threading.Event()).set()
        # dsh semantics: cancelling withdraws pending approvals (cancelled)
        for rid, a in list(self._approvals.items()):
            if a["sid"] == sid and a["decision"] is None:
                a["decision"] = "cancelled"
                a["event"].set()
        # pending ask-user questions are withdrawn too (cancelled answer)
        for rid, a in list(self._asks.items()):
            if a["sid"] == sid and a["answers"] is None:
                a["answers"] = {"cancelled": True}
                a["event"].set()

    def cancelled(self, sid):
        e = self._cancel.get(sid)
        return bool(e and e.is_set())

    def clear_cancel(self, sid):
        e = self._cancel.get(sid)
        if e:
            e.clear()

    # -- approvals (dsh user-approval seam: fail closed) --------------------
    def request_approval(self, request_id, sid, timeout):
        """Register a pending approval and wait for a decision (True=decided)."""
        ev = threading.Event()
        self._approvals[request_id] = {"event": ev, "decision": None, "sid": sid}
        return ev.wait(timeout)

    def decide_approval(self, request_id, decision):
        a = self._approvals.get(request_id)
        if a is None or a["decision"] is not None:
            return False
        a["decision"] = decision
        a["event"].set()
        return True

    def approval_decision(self, request_id):
        a = self._approvals.get(request_id)
        return a["decision"] if a else None

    def pending_approvals(self, sid=None):
        return [{"request_id": rid, "sid": a["sid"]}
                for rid, a in self._approvals.items()
                if a["decision"] is None and (sid is None or a["sid"] == sid)]

    # -- ask-user question seam (dsh tool-ask-user port) --------------------
    def register_question(self, request_id, sid):
        """Register a pending question BEFORE emitting ask/pending, so an
        instant UI answer cannot race the registration."""
        self._asks[request_id] = {"event": threading.Event(),
                                  "answers": None, "sid": sid}

    def request_question(self, request_id, sid, timeout):
        """Wait for the UI answer. True = answered/cancelled, False = timeout.
        timeout <= 0 waits indefinitely (dsh 'legacy' mode)."""
        a = self._asks.get(request_id)
        if a is None:
            self.register_question(request_id, sid)
            a = self._asks[request_id]
        return a["event"].wait(timeout) if timeout and timeout > 0 \
            else bool(a["event"].wait())

    def decide_question(self, request_id, answers):
        a = self._asks.get(request_id)
        if a is None or a["answers"] is not None:
            return False
        a["answers"] = answers
        a["event"].set()
        return True

    def question_answers(self, request_id):
        a = self._asks.get(request_id)
        return a["answers"] if a else None

    def pending_questions(self, sid=None):
        return [{"request_id": rid, "sid": a["sid"]}
                for rid, a in self._asks.items()
                if a["answers"] is None and (sid is None or a["sid"] == sid)]

    def clear_question(self, request_id):
        self._asks.pop(request_id, None)

    def clear_approval(self, request_id):
        self._approvals.pop(request_id, None)

    # -- fork / delete / title -------------------------------------------------
    def fork(self, sid, at_seq=None):
        """Copy durable events (up to at_seq) into a new session."""
        s = self.open(sid)
        if s is None:
            return None
        new = self.create(cwd=s.cwd)
        for ev in s.events:
            if ev.get("type") not in DURABLE:
                continue
            if at_seq is not None and ev.get("seq", 0) >= at_seq:
                continue
            new.emit(ev["type"], **{k: v for k, v in ev.items()
                                    if k not in ("seq", "ts", "type")})
        new.emit("session/forked", from_session=sid, at_seq=at_seq)
        return new

    def delete(self, sid):
        if self.running(sid):
            return False
        with self._lock:
            if sid not in self._sessions and not (self.dir / sid).exists():
                return False
        # deleting a session removes its subagent descendants too (user rule,
        # dsh parity) — collect the whole tree via meta.json parent links
        children_map = {}
        try:
            dirs = list(self.dir.iterdir())
        except OSError:
            dirs = []
        for d in dirs:
            if not d.is_dir():
                continue
            mf = d / "meta.json"
            try:
                meta = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else {}
            except Exception:
                meta = {}
            par = meta.get("parent")
            if par:
                children_map.setdefault(par, []).append(d.name)
        victims, seen, frontier = [sid], {sid}, [sid]
        while frontier:
            cur = frontier.pop()
            for c in children_map.get(cur, []):
                if c not in seen:
                    seen.add(c)
                    victims.append(c)
                    frontier.append(c)
        for v in victims:                       # stop running descendants
            if v in self._running:
                self.cancel(v)
        with self._lock:
            for v in victims:
                self._sessions.pop(v, None)
        for v in victims:
            self._running.pop(v, None)
            self._cancel.pop(v, None)
            self._queues.pop(v, None)
            shutil.rmtree(self.dir / v, ignore_errors=True)
        return True

    def set_title(self, sid, title):
        s = self.open(sid)
        if s is None:
            return False
        meta = {"title": str(title).strip()[:120]}
        (s.dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return True

    # -- output offload -------------------------------------------------------
    def offload_output(self, sid, name, text):
        base = self.dir / (sid or "nosession") / "outputs"
        base.mkdir(parents=True, exist_ok=True)
        p = base / f"{name}_{int(time.time() * 1000)}.txt"
        p.write_text(text, encoding="utf-8", errors="replace")
        return str(p)
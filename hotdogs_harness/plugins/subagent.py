"""Subagent plugin: named child agents with a durable catalog (dsh-style).

dsh concepts adopted (simplified for hd):
- the root session is "lead"; children get model-facing names (auto agent-N
  or an explicit lowercase/digits/hyphens name)
- each child is its own session log + meta (name/parent/depth/label/status)
- capacity limit (subagents.max_parallel) and delegation depth limit
  (subagents.max_depth) bound the tree
- the parent log gets durable subagent/start + subagent/end events
- list_subagents mirrors dsh list_agents: running/inactive per member
"""
import json
import re
import threading
import time

from ..agent import Agent
from ..tools import Tool

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


class SubagentRuntime:
    def __init__(self, ctx):
        self.ctx = ctx
        self._lock = threading.Lock()
        self._active = {}  # child_id -> name

    def capacity(self):
        limit = int(self.ctx.config.get("subagents", "max_parallel", 4))
        return len(self._active), limit

    def register_active(self, child_id, name):
        with self._lock:
            self._active[child_id] = name

    def release_active(self, child_id):
        with self._lock:
            self._active.pop(child_id, None)


def _relay(ps, child_id, name, kind, **kw):
    """Live-only child activity relay to the parent (dsh step-process parity)."""
    try:
        ps.emit("subagent/activity", child_id=child_id, name=name,
                kind=kind, **kw)
    except Exception:
        pass


def _argbrief(args):
    try:
        if isinstance(args, dict):
            for k in ("command", "path", "query", "pattern", "url",
                      "task", "text"):
                if args.get(k):
                    return str(args[k])[:80].replace("\n", " ")
            return json.dumps(args, ensure_ascii=False)[:80]
        return str(args)[:80]
    except Exception:
        return ""


def _meta(ctx, sid):
    f = ctx.store.dir / sid / "meta.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _set_meta(ctx, sid, **kw):
    m = _meta(ctx, sid)
    m.update(kw)
    f = ctx.store.dir / sid / "meta.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")


def _allowed_models(ctx_):
    raw = str(ctx_.config.get("subagents", "allowed_models", "") or "")
    return {m.strip() for m in raw.split(",") if m.strip()}


def _resolve_child_model(ctx_, model_arg):
    """dsh subagent-model-selection port: (model, base_url, api_key, error).

    None = inherit the parent route; "" api_key = explicitly NO key (an entry
    with its own endpoint never bleeds the main provider key onto it).
    Empty arg -> the Settings default_model route (dsh defaultModel), else
    inherit the main model. An explicit arg must be listed in Settings ->
    Sub-agents allowed models; with an empty list only the current main model
    is permitted (dsh parity: disabled selection allows parent model only).
    Registry entries carrying their own base_url/api_key are honored."""
    p = ctx_.config
    arg = str(model_arg or "").strip()
    explicit = bool(arg)
    if not arg:
        arg = str(p.get("subagents", "default_model", "") or "").strip()
    if not arg:
        return (None, None, None, "")
    cur = str(p.get("provider", "model") or "").strip()
    allowed = _allowed_models(ctx_)
    if not allowed:
        if explicit and arg != cur:
            return (None, None, None,
                    "ERROR: subagent model selection is disabled — only the "
                    "main model (" + (cur or "?") + ") may be used; add allowed "
                    "models in Settings → Sub-agents")
        if explicit:
            return (None, None, None, "")
    elif arg not in allowed:
        return (None, None, None,
                "ERROR: model '" + arg + "' is not allowed for subagents "
                "(allowed: " + ", ".join(sorted(allowed)) + ")")
    entry = next((e for e in (p.get_top("models") or [])
                  if isinstance(e, dict) and e.get("id") == arg), None)
    if not entry:
        return (arg, None, None, "")
    bu = str(entry.get("base_url") or "") or None
    raw = entry.get("api_key")
    if raw:
        return (arg, bu, str(raw), "")
    return (arg, bu, "" if bu else None, "")


def _depth(ctx, sid):
    return int(_meta(ctx, sid).get("depth", 0))


def _siblings(ctx, parent_sid):
    """(session_id, meta) for every session whose meta parent == parent_sid."""
    out = []
    if not ctx.store.dir.exists():
        return out
    for d in sorted(ctx.store.dir.iterdir()):
        if not d.is_dir():
            continue
        m = _meta(ctx, d.name)
        if m.get("parent") == parent_sid:
            out.append((d.name, m))
    return out


def _auto_name(ctx, parent_sid):
    used = {m.get("name") for _, m in _siblings(ctx, parent_sid)}
    n = 1
    while f"agent-{n}" in used:
        n += 1
    return f"agent-{n}"


def setup(ctx):
    rt = SubagentRuntime(ctx)
    ctx.register_service("subagents", rt)

    def _spawn(ctx_, task, name=None, label=None, max_steps=None,
                model=None, **kw):
        task = str(task or "").strip()
        if not task:
            return "ERROR: empty task"
        parent_sid = ctx_.current_session_id
        if not parent_sid:
            return "ERROR: no active session to spawn from"
        max_depth = int(ctx_.config.get("subagents", "max_depth", 2))
        depth = _depth(ctx_, parent_sid) + 1
        if depth > max_depth:
            return (f"ERROR: delegation depth limit reached "
                    f"(max_depth={max_depth}, this would be depth {depth})")
        running, limit = rt.capacity()
        if running >= limit:
            return (f"ERROR: subagent capacity reached "
                    f"({running}/{limit} running)")
        c_model, c_base, c_key, c_err = _resolve_child_model(ctx_, model)
        if c_err:
            return c_err
        if name:
            name = str(name).strip().lower()
            if not NAME_RE.match(name):
                return ("ERROR: name must be 1-32 chars: lowercase letters, "
                        "digits or hyphens; start with a letter")
            if name == "lead":
                return "ERROR: 'lead' is reserved for the root session"
            if any(m.get("name") == name for _, m in _siblings(ctx_, parent_sid)):
                return f"ERROR: name '{name}' already used by a sibling"
        else:
            name = _auto_name(ctx_, parent_sid)
        child = ctx_.store.create()
        _set_meta(ctx_, child.id, name=name, parent=parent_sid, depth=depth,
                  label=str(label or "")[:120], status="running",
                  model=c_model or "main")
        ps = ctx_.store.open(parent_sid)
        if ps:
            ps.emit("subagent/start", name=name, child_id=child.id,
                    label=label or "", depth=depth,
                    model=c_model or "main")
        rt.register_active(child.id, name)
        agent = Agent(ctx_, child, max_steps=int(max_steps or 15),
                      model=c_model, base_url=c_base,
                      api_key=c_key)
        prompt = (f"YOU ARE SUBAGENT '{name}' — spawned by the parent session "
                  f"to complete one self-contained task.\n"
                  f"TASK: {task}\n\n"
                  "Work autonomously with your tools and end with a clear "
                  "final report of what you did and found.")
        final, errors, reason = None, [], "completed"
        t0 = time.time()
        try:
            for ev in agent.run(prompt):
                t = ev["type"]
                if t == "tool/call" and ps:
                    for c in ev.get("calls", []):
                        _relay(ps, child.id, name, "tool",
                               tool=str(c.get("name", "?")),
                               detail=_argbrief(c.get("args")))
                elif t == "assistant/message" and ev.get("content"):
                    final = ev["content"]
                    if ps:
                        _relay(ps, child.id, name, "msg",
                               text=ev["content"][:160].replace("\n", " "))
                elif t == "turn/error":
                    errors.append(ev.get("error", ""))
                    reason = "error"
                elif t == "turn/end":
                    r = ev.get("reason")
                    if r in ("max_steps", "cancelled"):
                        reason = r
                if ctx_.store.cancelled(parent_sid):
                    # parent cancel must propagate to the child (dsh semantics)
                    ctx_.store.cancel(child.id)
                    reason = "cancelled"
                    break
        except Exception as e:
            errors.append(f"{type(e).__name__}: {e}")
            reason = "error"
        finally:
            rt.release_active(child.id)
        dur = round(time.time() - t0, 1)
        output = final or "(no final message)"
        if errors:
            output += "\n\nErrors: " + "; ".join(errors)
        _set_meta(ctx_, child.id, status=reason,
                  summary=output[:300].replace("\n", " "))
        if ps:
            ps.emit("subagent/end", name=name, child_id=child.id,
                    status=reason, duration_s=dur,
                    summary=output[:200].replace("\n", " "))
        return (f"[subagent '{name}' session {child.id} status={reason}]\n"
                f"--- report ---\n{output}")

    def _list(ctx_, **kw):
        parent_sid = ctx_.current_session_id
        if not parent_sid:
            return "ERROR: no active session"
        running, limit = rt.capacity()
        max_depth = int(ctx_.config.get("subagents", "max_depth", 2))
        lines = [f"subagent tree (root: lead = {parent_sid})  "
                 f"capacity: {running}/{limit}  max_depth: {max_depth}"]

        def walk(sid, depth):
            for csid, m in _siblings(ctx_, sid):
                nm = m.get("name", csid)
                act = ("running" if ctx_.store.running(csid)
                       else m.get("status", "inactive"))
                line = (f"{'  ' * depth}- {nm} ({csid}) depth={depth} [{act}]")
                if m.get("label"):
                    line += f" — {m['label']}"
                lines.append(line)
                if depth < max_depth:
                    walk(csid, depth + 1)

        walk(parent_sid, 1)
        return "\n".join(lines)

    ctx.tools.register(Tool(
        name="spawn_subagent",
        description=("Spawn a named sub-agent (own session, own step budget) "
                     "for a self-contained task; returns its final report. "
                     "Name is lowercase letters/digits/hyphens (auto agent-N "
                     "when omitted). Capacity and depth limited; optional "
                     "model override when allowed in Settings → Sub-agents."),
        parameters={"type": "object", "properties": {
            "task": {"type": "string",
                     "description": "what the sub-agent must accomplish"},
            "name": {"type": "string",
                     "description": "optional name (auto agent-N if omitted)"},
            "label": {"type": "string", "description": "short display label"},
            "max_steps": {"type": "integer",
                          "description": "step budget (default 15)"},
            "model": {"type": "string",
                      "description": "optional model id for this child — must "
                                     "be listed in Settings → Sub-agents "
                                     "(omitted = main model)"},
        }, "required": ["task"]},
        func=_spawn, plugin="subagent",
    ))
    ctx.tools.register(Tool(
        name="list_subagents",
        description=("List the sub-agent tree rooted at this session: names, "
                     "ids, depth, activity (running/inactive) and labels."),
        parameters={"type": "object", "properties": {}},
        func=_list, readonly=True, plugin="subagent",
    ))
"""Commands plugin — dsh CommandDefinition registry + plan-mode tool.

Commands run WITHOUT a model message: the handler acts on the session
directly and logs a durable `command/run` event (dsh commands seam).
Plan mode is soft guidance (dsh plan.md): a prompt section while active,
ended by the `exit_plan_mode` tool or `/plan off`.
"""

from ..tools import Tool


def setup(ctx):
    # -- exit_plan_mode tool (readonly: it only flips a logged flag) --------
    def exit_plan_mode(_ctx, **_kw):
        sid = _ctx.current_session_id
        if sid:
            s = _ctx.store._sessions.get(sid)
            if s is not None:
                s.emit("plan/mode", active=False, source="tool")
        return "Plan mode exited. Present your plan and continue."

    ctx.tools.register(Tool(
        name="exit_plan_mode",
        description=("Leave plan mode after presenting a complete plan. "
                     "Only usable while plan mode is active."),
        parameters={"type": "object", "properties": {}},
        func=exit_plan_mode,
        readonly=True,
        plugin="commands",
    ))

    # -- command registry ----------------------------------------------------
    commands = ctx.commands

    def cmd_help(_ctx, session, args):
        items = sorted(commands.items())
        return "\n".join(f"/{n} — {d['description']}" for n, d in items)

    def cmd_compact(_ctx, session, args):
        from ..agent import run_compaction
        r = run_compaction(_ctx, session, manual=True)
        if r.get("skipped"):
            return "compaction skipped: " + r["skipped"]
        if r.get("error"):
            return "compaction failed: " + r["error"]
        return (f"compacted {r.get('shadowed', 0)} events → "
                f"summary ({r.get('summary_chars', 0)} chars)")

    def cmd_plan(_ctx, session, args):
        arg = str(args or "").strip().lower()
        if arg in ("off", "false", "0"):
            active = False
        else:
            active = True  # "/plan" or "/plan on"
        session.emit("plan/mode", active=active, source="command")
        return ("plan mode ON — investigate and plan, no mutations"
                if active else "plan mode OFF")

    def cmd_goal(_ctx, session, args):
        text = str(args or "").strip()
        session.emit("goal/set", text=text)
        return "goal set: " + (text[:200] if text else "(cleared)")

    def cmd_policy(_ctx, session, args):
        pol = str(args or "").strip().lower()
        if pol not in ("auto", "ask", "never"):
            return "usage: /policy auto|ask|never"
        session.emit("approval/policy", policy=pol)
        return "approval policy → " + pol

    def cmd_mode(_ctx, session, args):
        m = str(args or "").strip().lower()
        if m not in ("standard", "minimal", "creative"):
            return "usage: /mode standard|minimal|creative"
        _ctx.config.set("agent", "mode", m)
        _ctx.emit("settings/updated")
        return "mode → " + m

    def cmd_export(_ctx, session, args):
        return f"export: GET /api/sessions/{session.id}/export"

    commands["help"] = {"description": "list commands", "handler": cmd_help}
    commands["compact"] = {
        "description": "summarize older history (compaction)",
        "handler": cmd_compact}
    commands["plan"] = {
        "description": "toggle plan mode (/plan or /plan off)",
        "handler": cmd_plan}
    commands["goal"] = {
        "description": "set the session goal (/goal <text>)",
        "handler": cmd_goal, "input": "goal text"}
    commands["policy"] = {
        "description": "approval policy (/policy auto|ask|never)",
        "handler": cmd_policy}
    commands["mode"] = {
        "description": "switch mode (/mode standard|minimal|creative)",
        "handler": cmd_mode}
    commands["export"] = {
        "description": "export the session log",
        "handler": cmd_export}

    ctx.emit("commands/registered", commands=sorted(commands))
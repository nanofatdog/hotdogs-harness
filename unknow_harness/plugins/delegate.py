"""Delegate plugin: run a sub-agent on a self-contained goal.

The child gets its own session log and runs the same loop with a smaller
step budget; the parent only sees the child's final report.
"""
from ..agent import Agent
from ..tools import Tool


def setup(ctx):
    def _delegate(ctx_, goal, context="", max_steps=15, model=None, **kw):
        goal = str(goal).strip()
        if not goal:
            return "ERROR: empty goal"
        c_model, c_base, c_key, c_err = None, None, None, ""
        try:
            from .subagent import _resolve_child_model
            c_model, c_base, c_key, c_err = _resolve_child_model(ctx_, model)
        except Exception:
            c_model, c_base, c_key, c_err = None, None, None, ""
        if c_err:
            return c_err
        child = ctx_.store.create()
        agent = Agent(ctx_, child, max_steps=int(max_steps),
                      model=c_model, base_url=c_base,
                      api_key=c_key)
        prompt = (f"GOAL: {goal}\n\n"
                  f"CONTEXT FROM PARENT:\n{context or '(none)'}\n\n"
                  "Work autonomously with your tools and end with a clear "
                  "final report of what you did and found.")
        final = None
        errors = []
        for ev in agent.run(prompt):
            if ev["type"] == "assistant/message" and ev.get("content"):
                final = ev["content"]
            elif ev["type"] == "turn/error":
                errors.append(ev.get("error", ""))
        report = final or "(the sub-agent produced no final message)"
        if errors:
            report += "\n\nErrors seen: " + "; ".join(errors)
        return f"[sub-agent session: {child.id}]\n--- report ---\n{report}"

    ctx.tools.register(Tool(
        name="delegate_task",
        description=("Spawn a sub-agent with its own session to complete a "
                     "self-contained goal; returns its report. Use for heavy "
                     "or side tasks you don't want in the main thread."),
        parameters={"type": "object", "properties": {
            "goal": {"type": "string", "description": "what the sub-agent must accomplish"},
            "context": {"type": "string", "description": "relevant background for the sub-agent"},
            "max_steps": {"type": "integer", "description": "step budget (default 15)"},
            "model": {"type": "string", "description": "optional model id for the child (must be allowed in Settings → Sub-agents; omitted = main model)"},
        }, "required": ["goal"]},
        func=_delegate, plugin="delegate",
    ))
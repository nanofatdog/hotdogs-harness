"""Todo plugin (dsh-style): todo_write replaces the whole list, last-write-wins.

Deliberately minimal like dsh's TodoItem: a content line + a three-state
status (pending | in_progress | completed). The complete list is stored as
one durable session event (todo/write) — no per-item identity needed.
"""
from ..tools import Tool

STATUSES = ("pending", "in_progress", "completed")
MARKS = {"pending": "[ ]", "in_progress": "[>]", "completed": "[x]"}


def setup(ctx):
    def _todo_write(ctx_, todos, **kw):
        sid = ctx_.current_session_id
        if not sid:
            return "ERROR: no active session"
        if not isinstance(todos, list):
            return "ERROR: todos must be a list of {content, status} objects"
        if len(todos) > 100:
            return "ERROR: todo list too long (max 100 items)"
        clean = []
        for i, t in enumerate(todos):
            if not isinstance(t, dict):
                return f"ERROR: item {i} must be an object"
            content = str(t.get("content", "")).strip()
            status = str(t.get("status", "pending")).strip()
            if not content:
                return f"ERROR: item {i} has empty content"
            if status not in STATUSES:
                return (f"ERROR: item {i} status must be one of "
                        f"{', '.join(STATUSES)}")
            clean.append({"content": content[:200], "status": status})
        s = ctx_.store.open(sid)
        if s is None:
            return "ERROR: session not found"
        s.emit("todo/write", todos=clean)
        done = sum(1 for t in clean if t["status"] == "completed")
        lines = [f"todo list updated: {len(clean)} items ({done} completed)"]
        for t in clean:
            lines.append(f"{MARKS[t['status']]} {t['content']}")
        return "\n".join(lines)

    ctx.tools.register(Tool(
        name="todo_write",
        description=("Write the whole todo list for this session "
                     "(last-write-wins replacement). Each item: {content, "
                     "status: pending|in_progress|completed}. Use it to track "
                     "multi-step work; the full list replaces the previous one."),
        parameters={"type": "object", "properties": {
            "todos": {
                "type": "array",
                "description": "the complete replacement list",
                "items": {"type": "object", "properties": {
                    "content": {"type": "string",
                                "description": "short imperative line"},
                    "status": {"type": "string",
                               "enum": list(STATUSES)},
                }, "required": ["content", "status"]},
            },
        }, "required": ["todos"]},
        func=_todo_write, plugin="todo",
    ))
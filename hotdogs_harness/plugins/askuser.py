"""Ask-user question tool — port of dsh tool-ask-user (blocking, UI-answered).

The model calls ask_user_question with one or more questions; the tool emits a
durable ask/pending event (SSE -> the web UI renders an answer card), blocks
until the user answers via POST /api/sessions/<id>/answer, and returns the
answers as an ordinary tool result. Mirrors hh's approval seam (store
registry + threading.Event). Headless runs (no web subscriber) get an error
string back so the agent can proceed instead of hanging.
"""
import json
import uuid

from ..tools import Tool

DESCRIPTION = (
    "Ask the user a concise question when you need confirmation, a choice, or "
    "missing information before proceeding. The questions appear as a card in "
    "the web UI; this tool blocks until the user answers and returns the "
    "answers as the tool result. Use it sparingly — only when you truly "
    "cannot proceed without the user."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "description": "Questions to ask the user before continuing.",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string",
                           "description": "Stable id for this question; echoed in the answer."},
                    "question": {"type": "string",
                                 "description": "The specific question to ask the user."},
                    "header": {"type": "string",
                               "description": "Optional short heading, e.g. 'Confirm' or 'Choose Mode'."},
                    "options": {
                        "type": "array",
                        "description": "Optional choices. If you recommend one, put it "
                                       "first and append '(Recommended)' to that label.",
                        "items": {"type": "object", "properties": {
                            "label": {"type": "string",
                                      "description": "Short user-facing option label."},
                            "description": {"type": "string",
                                            "description": "One sentence explaining the tradeoff."},
                        }},
                    },
                    "multi_select": {"type": "boolean",
                                     "description": "Allow more than one choice. Defaults to false."},
                },
                "required": ["id", "question"],
            },
        },
    },
    "required": ["questions"],
}


def setup(ctx):
    def _ask_user(ctx, questions):
        sid = getattr(ctx, "current_session_id", None)
        store = getattr(ctx, "store", None)
        if not sid or store is None or not store.has_subscribers(sid):
            return ("ERROR: ask_user_question needs the web UI with this session "
                    "open (no live listener). Nobody can answer in this mode — "
                    "proceed with your best judgment or put the question in your "
                    "final reply.")
        if not isinstance(questions, list) or not questions:
            return "ERROR: questions must be a non-empty list"
        qs = []
        for i, q in enumerate(questions):
            if isinstance(q, str):
                q = {"id": f"q{i + 1}", "question": q}
            if not isinstance(q, dict) or not q.get("question"):
                continue
            item = {"id": str(q.get("id") or f"q{i + 1}"),
                    "question": str(q.get("question"))}
            if q.get("header"):
                item["header"] = str(q["header"])
            opts = q.get("options")
            if isinstance(opts, list) and opts:
                clean = []
                for o in opts:
                    if isinstance(o, dict) and o.get("label"):
                        entry = {"label": str(o["label"])}
                        if o.get("description"):
                            entry["description"] = str(o["description"])
                        clean.append(entry)
                if clean:
                    item["options"] = clean
            if q.get("multi_select"):
                item["multi_select"] = True
            qs.append(item)
        if not qs:
            return "ERROR: no valid questions (each needs id + question)"
        rid = "ask_" + uuid.uuid4().hex[:12]
        session = store.open(sid)
        # register BEFORE emitting so an instant UI answer can't miss the seam
        store.register_question(rid, sid)
        session.emit("ask/pending", request_id=rid, questions=qs)
        timeout = float(ctx.config.get("agent", "ask_timeout", 1800) or 0)
        answered = store.request_question(rid, sid, timeout)
        answers = store.question_answers(rid)
        store.clear_question(rid)
        if not answered or answers is None:
            session.emit("ask/timedout", request_id=rid)
            return (f"TIMEOUT: the user did not answer within the limit "
                    f"({timeout}s). Proceed with your best judgment, or state "
                    "the question in your final reply.")
        if isinstance(answers, dict) and answers.get("cancelled"):
            session.emit("ask/answered", request_id=rid, answers=answers)
            return ("CANCELLED: the user cancelled while the question was "
                    "pending — do not proceed with this step.")
        session.emit("ask/answered", request_id=rid, answers=answers)
        return json.dumps({"answers": answers}, ensure_ascii=False)

    ctx.tools.register(Tool(
        name="ask_user_question",
        description=DESCRIPTION,
        parameters=SCHEMA,
        func=_ask_user,
        plugin="askuser",
    ))
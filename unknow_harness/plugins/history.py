"""Session search plugin: find anything across past session logs (cross-session search). Reads sessions/<id>/log.jsonl — the source of truth —
and returns matching events with session id, time, type and a snippet."""
import json
import time

from ..tools import Tool

# metadata keys whose values are not searchable content
SKIP_KEYS = {"type", "seq", "ts", "id", "workdir", "request_id", "call_id",
             "session_id", "tool", "name"}


def _texts(obj):
    """Collect searchable strings from an event payload (skip metadata keys)."""
    out = []

    def walk(v, depth=0):
        if depth > 6:
            return
        if isinstance(v, str):
            if v.strip():
                out.append(v)
        elif isinstance(v, dict):
            for k, x in v.items():
                if k in SKIP_KEYS:
                    continue
                walk(x, depth + 1)
        elif isinstance(v, list):
            for x in v[:200]:
                walk(x, depth + 1)

    walk(obj)
    return "\n".join(out)


def _session_search(ctx, query, limit=10, session_id=None, max_sessions=200):
    q = str(query or "").strip().lower()
    if not q:
        return "ERROR: empty query"
    try:
        limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit = 10
    try:
        max_sessions = max(1, min(int(max_sessions), 500))
    except (TypeError, ValueError):
        max_sessions = 200
    root = ctx.home / "sessions"
    if not root.exists():
        return "ERROR: no sessions directory"
    dirs = [d for d in root.iterdir() if (d / "log.jsonl").exists()]
    if session_id:
        dirs = [d for d in dirs if d.name == str(session_id)]
    try:
        dirs.sort(key=lambda d: (d / "log.jsonl").stat().st_mtime, reverse=True)
    except OSError:
        pass
    matches = []
    scanned = 0
    for d in dirs[:max_sessions]:
        scanned += 1
        try:
            lines = (d / "log.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for ln in lines:
            try:
                ev = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue
            text = _texts(ev)
            low = text.lower()
            i = low.find(q)
            if i < 0:
                continue
            snippet = text[max(0, i - 60):i + 180].replace("\n", " ")
            ts = ev.get("ts")
            matches.append({
                "session": d.name,
                "type": ev.get("type", ""),
                "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
                        if isinstance(ts, (int, float)) else "",
                "snippet": snippet,
            })
            if len(matches) >= limit:
                break
        if len(matches) >= limit:
            break
    return json.dumps({
        "query": query,
        "scanned_sessions": scanned,
        "match_count": len(matches),
        "results": matches,
        "note": "showing first matches only — narrow the query or pass session_id"
                if len(matches) >= limit else "",
    }, ensure_ascii=False)


def setup(ctx):
    ctx.tools.register(Tool(
        name="session_search",
        description=("Search past session logs (all sessions, or one via session_id) for a query. "
                     "Returns matching events with session id, time, type and a snippet. "
                     "Use to recall what was said or done in earlier conversations. "
                     "Results are newest-session-first and INCLUDE the current conversation — "
                     "if the current turn's own text dominates the matches, narrow the query "
                     "or pass session_id of an older session."),
        parameters={"type": "object", "properties": {
            "query": {"type": "string", "description": "text to find (case-insensitive substring)"},
            "limit": {"type": "integer", "description": "max matches (default 10, max 50)"},
            "session_id": {"type": "string", "description": "restrict to one session (optional)"},
        }, "required": ["query"]},
        func=_session_search, readonly=True, plugin="history",
    ))
"""The agent loop: turn -> step* -> turn/end. Everything durable is logged.

Design notes (from dsh + published harness research):
- the session log is the source of truth; model history is projected from it
- iteration budget + cancellation prevent runaway loops
- read-only tool calls run in parallel; everything else stays serial
- live frames (assistant/chunk, step/start) are broadcast but not persisted
"""
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

from .prompt import build_system_prompt
from .session import text_tokens


IMG_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}
MAX_INLINE_IMGS = 4
MAX_INLINE_IMG_BYTES = 5 * 1024 * 1024


def _model_modalities(ctx, model_ov=None):
    """dsh inputModalities for the effective model: the registry
    entry wins; unlisted models stay text-only (advisory catalog semantics)."""
    mid = str(model_ov or ctx.config.get("provider", "model") or "").strip()
    reg = [e for e in (ctx.config.get_top("models") or []) if isinstance(e, dict)]
    entry = next((e for e in reg if e.get("id") == mid), None)
    if entry is None:
        return "text"
    return str(entry.get("input_modalities") or "text").lower()


def wire_messages(messages, ctx, model_ov=None, base_ov=None):
    """dsh prepareImages port (inline flavor): uploaded-image paths
    inside user messages become image_url content blocks when the effective
    model declares the 'image' input modality. Non-vision models keep text and
    get an honest note. History stays text-only — conversion is wire-only,
    applied per request, never mutating the session log."""
    import base64 as _b64
    import pathlib as _pl
    import re as _re
    try:
        vision = "image" in _model_modalities(ctx, model_ov)
    except Exception:
        vision = False
    pat = _re.compile(r"- image: (\S+) \(")
    out = []
    for m in messages:
        content = m.get("content")
        if m.get("role") != "user" or not isinstance(content, str) or "- image: " not in content:
            out.append(m)
            continue
        paths = pat.findall(content)
        if not paths:
            out.append(m)
            continue
        text = _re.sub(r"- image: \S+ \([^\n]*\)\n?", "", content)
        if vision:
            blocks = [{"type": "text", "text": text}]
            n = 0
            for pth in paths:
                if n >= MAX_INLINE_IMGS:
                    break
                try:
                    fp = _pl.Path(pth)
                    if not fp.is_file():
                        continue
                    size = fp.stat().st_size
                    if size == 0 or size > MAX_INLINE_IMG_BYTES:
                        continue
                    mime = IMG_MIME.get(fp.suffix.lower(), "image/png")
                    b64 = _b64.b64encode(fp.read_bytes()).decode("ascii")
                    blocks.append({"type": "image_url",
                                   "image_url": {"url": "data:%s;base64,%s" % (mime, b64)}})
                    n += 1
                except Exception:
                    continue
            if n < len(paths):
                blocks[0]["text"] += ("\n[note: %d of %d image(s) not attached — "
                                      "missing or over %dMB]" % (len(paths) - n, len(paths),
                                                                 MAX_INLINE_IMG_BYTES // 1048576))
            out.append({"role": "user", "content": blocks})
        else:
            mid = str(model_ov or ctx.config.get("provider", "model") or "?")
            text += ("\n[note: model '%s' does not read images — %d image "
                     "attachment(s) are not visible; ask the user to describe "
                     "them or switch to a vision model]" % (mid, len(paths)))
            out.append({"role": "user", "content": text})
    return out


class Agent:
    def __init__(self, ctx, session, max_steps=None, model=None,
                 base_url=None, api_key=None):
        self.ctx = ctx
        self.session = session
        self.max_steps = int(max_steps or ctx.config.get("agent", "max_steps", 40))
        self._step = 0
        # sub-agent model override (dsh subagent-model-selection port) —
        # per-Agent attributes, never mutate the shared adapter (thread-safe)
        self.model_ov = str(model or "").strip() or None
        self.base_url_ov = str(base_url or "").strip() or None
        self.api_key_ov = api_key if api_key is not None else None

    def run(self, user_text):
        """Generator of live events for the surface (CLI / web UI)."""
        ctx, session = self.ctx, self.session
        prev_session = ctx.current_session_id
        prev_cwd = getattr(ctx, "current_cwd", None)
        ctx.current_session_id = session.id
        ctx.current_cwd = session.cwd
        session.store.clear_cancel(session.id)
        self._auto_compact()
        try:
            session.emit("turn/start", preview=user_text[:100])
            session.emit("user/message", content=user_text)
            yield {"type": "turn/start"}
            yield {"type": "user/message", "content": user_text}
            reason = "done"
            while self._step < self.max_steps:
                self._step += 1
                session.emit("step/start", step=self._step)
                yield {"type": "step/start", "step": self._step}
                # _step_once is a generator: forward its events, then read
                # its return value (False = turn done, True = keep stepping)
                cont = None
                gen = self._step_once()
                try:
                    while True:
                        yield next(gen)
                except StopIteration as e:
                    cont = e.value
                if not cont:
                    break
                if session.store.cancelled(session.id):
                    reason = "cancelled"
                    break
            else:
                reason = "max_steps"
            session.emit("turn/end", reason=reason, steps=self._step)
            yield {"type": "turn/end", "reason": reason, "steps": self._step}
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            session.emit("turn/error", error=err)
            yield {"type": "turn/error", "error": err}
        finally:
            ctx.current_session_id = prev_session
            ctx.current_cwd = prev_cwd

    # -- internals ----------------------------------------------------------
    def _step_once(self):
        ctx, session = self.ctx, self.session
        messages = session.project_messages()
        system = build_system_prompt(ctx)
        full = ([{"role": "system", "content": system}] +
                wire_messages(messages, ctx, self.model_ov, self.base_url_ov))
        tools = ctx.tools.schemas() or None
        effort = ctx.config.get("agent", "think_level", "auto")
        _cw, mt = ctx.config.model_capacity()
        final = None
        reasoning_parts = []
        for kind, payload in ctx.llm().stream_chat(full, tools,
                                                   reasoning_effort=effort,
                                                   max_tokens=mt,
                                                   model=self.model_ov,
                                                   base_url=self.base_url_ov,
                                                   api_key=self.api_key_ov):
            if kind == "chunk":
                ev = {"type": "assistant/chunk", "text": payload}
                session.store.broadcast(session.id, ev)  # live frame, not logged
                yield ev
            elif kind == "reasoning":
                reasoning_parts.append(payload)
                ev = {"type": "assistant/reasoning_delta", "text": payload}
                session.store.broadcast(session.id, ev)  # live frame, not logged
                yield ev
            elif kind == "final":
                final = payload
        if final is None:
            final = {"content": None, "tool_calls": []}
        u = final.get("usage")
        if u:
            session.set_last_usage(u)   # real provider tokens → % display + auto-compact trigger
        # thinking: one durable event with the full reasoning text (the live
        # deltas above are broadcast only) — rendered above the answer and
        # reopenable from the log on replay
        reasoning = "".join(reasoning_parts) or final.get("reasoning_content") or ""
        if reasoning.strip():
            session.emit("assistant/reasoning", content=reasoning)
            yield {"type": "assistant/reasoning", "content": reasoning}
        tcs = _normalize_tool_calls(final.get("tool_calls") or [])
        session.emit(
            "assistant/message",
            content=final.get("content"),
            tool_calls=[{"id": t["id"], "name": t["name"],
                         "arguments": t["arguments"]} for t in tcs],
        )
        yield {"type": "assistant/message", "content": final.get("content"),
               "tool_calls": [{"id": t["id"], "name": t["name"],
                               "args": t["args"]} for t in tcs]}
        if not tcs:
            return False  # nothing owed -> turn ends
        session.emit("tool/call",
                     calls=[{"id": t["id"], "name": t["name"],
                             "args": t["args"]} for t in tcs])
        yield {"type": "tool/call",
               "calls": [{"id": t["id"], "name": t["name"],
                          "args": t["args"]} for t in tcs]}
        for r in self._execute(tcs):
            session.emit("tool/result", id=r["id"], name=r["name"],
                         content=r["content"])
            yield {"type": "tool/result", "id": r["id"],
                   "name": r["name"], "content": r["content"]}
        return True  # tools owe another request -> next step

    # -- compaction (dsh seam: lock start/end + summary shadows old seqs) ----
    def _auto_compact(self):
        """Smart trigger: max(weighted estimate incl. system prompt, REAL
        provider prompt_tokens) >= the ratio (0.50 for windows >=512K else
        0.75 — override via compaction.threshold_percent), or durable event count
        >= max_events. A post-failure cooldown keeps a dead summarizer from being
        hammered every turn."""
        ctx, session = self.ctx, self.session
        max_events = int(ctx.config.get("compaction", "max_events", 120))
        cw, _ = ctx.config.model_capacity()
        try:
            mf = session.dir / "meta.json"
            if mf.exists():
                cool = float((json.loads(mf.read_text(encoding="utf-8")) or {})
                             .get("compaction_cooldown_until") or 0)
                if cool > time.time():
                    return
        except Exception:
            pass
        est = session.estimate_tokens()
        try:
            est += text_tokens(build_system_prompt(ctx))
        except Exception:
            pass
        real = int((session.last_usage or {}).get("prompt_tokens") or 0)
        pct = float(ctx.config.get("compaction", "threshold_percent", 0) or 0)
        if pct <= 0:
            pct = 0.50 if cw >= 512_000 else 0.75   # small-window floor
        tok_hit = cw > 0 and max(est, real) >= int(cw * pct)
        if len(session.events) >= max_events or tok_hit:
            try:
                run_compaction(ctx, session, manual=False)
            except Exception as e:
                ctx.log(f"auto-compaction failed: {e}")

    # -- approvals (dsh user-approval seam: fail closed) ----------------------
    def _effective_policy(self):
        """Last approval/policy event wins; else config default (dsh fold)."""
        policy = None
        for ev in self.session.events:
            if ev.get("type") == "approval/policy":
                policy = ev.get("policy")
        return str(policy or self.ctx.config.get("approvals", "policy", "auto")).lower()

    def _approval_for(self, t, tool):
        """Return 'allowed-once' or a closed reject reason (dsh semantics)."""
        ctx, session = self.ctx, self.session
        policy = self._effective_policy()
        if policy == "auto":
            return "allowed-once"
        rid = "apr_" + uuid.uuid4().hex[:10]
        session.emit("approval/asked", request_id=rid, tool=t["name"],
                     args=_brief_args(t["args"]), call_id=t["id"])
        if policy == "never":
            # deterministic reject without dispatching an answerer
            session.emit("approval/decided", request_id=rid,
                         decision="rejected", reason="policy=never")
            return "rejected"
        # policy == ask: dispatch to the answerer; fail closed when none
        if not ctx.store.has_subscribers(session.id):
            decision, reason = "unavailable", "no interactive answerer"
        else:
            timeout = int(ctx.config.get("approvals", "timeout", 300))
            answered = ctx.store.request_approval(rid, session.id, timeout)
            decision = ctx.store.approval_decision(rid) if answered else None
            if decision is None:
                reason = ("cancelled by user" if session.store.cancelled(session.id)
                          else f"timeout after {timeout}s")
                decision = "cancelled"
            else:
                reason = ""
        session.emit("approval/decided", request_id=rid, decision=decision,
                     reason=reason)
        ctx.store.clear_approval(rid)
        return decision if decision == "allowed-once" else decision

    def _execute(self, tcs):
        """Approval gate first, then read-only parallel / serial execution.
        Results come back in the original call order."""
        ctx = self.ctx
        results = {}
        pending = []
        for t in tcs:
            tool = ctx.tools.get(t["name"])
            if tool is not None and not tool.readonly:
                verdict = self._approval_for(t, tool)
                if verdict != "allowed-once":
                    results[t["id"]] = (
                        f"ERROR: action not approved ({verdict}). "
                        f"Do not retry this call — tell the user it was blocked.")
                    continue
            pending.append(t)
        read_ids = {t["id"] for t in pending
                    if (tool := ctx.tools.get(t["name"])) and tool.readonly}
        if len(read_ids) > 1:
            with ThreadPoolExecutor(max_workers=min(4, len(read_ids))) as ex:
                futs = {ex.submit(ctx.tools.execute, t["name"], t["args"], t["id"]): t["id"]
                        for t in pending if t["id"] in read_ids}
                for fut in as_completed(futs):
                    try:
                        results[futs[fut]] = fut.result()
                    except Exception as e:
                        results[futs[fut]] = f"ERROR: {e}"
        for t in pending:
            if t["id"] not in results:
                results[t["id"]] = ctx.tools.execute(t["name"], t["args"], t["id"])
        return [{"id": t["id"], "name": t["name"],
                 "content": results.get(t["id"], "ERROR: no result")}
                for t in tcs]


def _brief_args(args):
    try:
        s = json.dumps(args, ensure_ascii=False)
    except Exception:
        s = str(args)
    return s[:600]


def run_compaction(ctx, session, manual=False):
    """Structured compaction: keep the last `keep_user_turns` user turns verbatim;
    everything before the boundary is replaced by a structured summary.

    Quality guarantees:
    - CHAINED: a prior summary (if any) is folded into the new transcript, so
      repeated compactions never lose earlier facts
    - STRUCTURED: GOAL/DECISIONS/FILES/CODE/RESULTS/OPEN TASKS/PREFERENCES
      sections; exact identifiers preserved verbatim; summary in the
      conversation's language
    - RETRY: one retry on empty/failed summary; shadowed events stay in the
      log (the log is the archive — nothing is deleted)
    """
    keep = int(ctx.config.get("compaction", "keep_user_turns", 6))
    user_seqs = [ev.get("seq") for ev in session.events
                 if ev.get("type") == "user/message" and isinstance(ev.get("seq"), int)]
    if len(user_seqs) <= keep:
        return {"skipped": f"only {len(user_seqs)} user turns (keep={keep})"}
    cutoff = user_seqs[-keep]
    shadowed = [ev for ev in session.events
                if isinstance(ev.get("seq"), int) and ev["seq"] < cutoff]
    prior = ""
    for ev in session.events:
        if ev.get("type") == "compaction/summary" and ev.get("summary"):
            prior = ev.get("summary")   # latest wins — it already carries earlier ones
    lines = []
    if prior:
        lines.append("PRIOR SUMMARY (from an earlier compaction — carry its key facts forward):\n"
                     + prior)
    for ev in shadowed:
        t = ev.get("type")
        if t == "user/message":
            lines.append("USER: " + str(ev.get("content", ""))[:1500])
        elif t == "assistant/message":
            c = ev.get("content")
            if c:
                lines.append("ASSISTANT: " + str(c)[:1500])
            elif ev.get("tool_calls"):
                names = ", ".join(tc.get("name", "?") for tc in ev["tool_calls"])
                lines.append("ASSISTANT (tools): " + names)
        elif t == "tool/result":
            lines.append("TOOL " + str(ev.get("name", "")) + ": "
                         + str(ev.get("content", ""))[:400])
    transcript = "\n".join(lines)[-60000:]
    session.emit("compaction/start", turn=None, manual=bool(manual))
    prompt = (
        "You are compacting a working conversation so work can continue seamlessly.\n"
        "Write a structured summary using these sections (skip any that are empty):\n"
        "1. GOAL — what the user is trying to achieve, current state\n"
        "2. DECISIONS — choices made and why\n"
        "3. FILES/PATHS/URLS — every one mentioned, with its role\n"
        "4. CODE/COMMANDS — key snippets or commands and their outcomes\n"
        "5. RESULTS — important findings or outputs\n"
        "6. OPEN TASKS — unfinished work and next steps\n"
        "7. PREFERENCES — user constraints, style or rules they stated\n"
        "Preserve exact identifiers (paths, names, numbers, error messages) verbatim.\n"
        "Write the summary in the same language as the conversation. Max 900 words.\n\n"
        + transcript)
    summary, err = "", ""
    for attempt in (1, 2):
        try:
            llm = ctx.llm()
            final = None
            for kind, payload in llm.stream_chat([{"role": "user", "content": prompt}], None):
                if kind == "final":
                    final = payload
            summary = ((final or {}).get("content") or "").strip()
            err = "" if summary else "empty summary from model"
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        if summary or attempt == 2:
            break
        time.sleep(1.0)
    if not summary:
        # deterministic fallback: compact anyway with a structured
        # extraction (no LLM) + set the anti-thrash cooldown, instead of giving up.
        summary = _fallback_summary(transcript, prior)
        err = (err or "summarizer unavailable") + " — deterministic fallback"
        try:
            session.set_compaction_cooldown(600)
        except Exception:
            pass
    llm = ctx.llm()
    session.emit("compaction/summary", summary=summary, error=err,
                 shadowed_upto=cutoff - 1, shadowed_count=len(shadowed),
                 provider="openai-compat", model=(llm.model if llm else ""))
    session.emit("compaction/end", turn=None, manual=bool(manual), error=err or None)
    return {"summary_chars": len(summary), "shadowed": len(shadowed),
            "shadowed_upto": cutoff - 1, "error": err}


def _fallback_summary(transcript, prior):
    """Deterministic fallback summary (no LLM): prior summary carried
    forward, user turns verbatim, identifiers harvested (paths/URLs/filenames) —
    compaction never fully fails even when the summarizer is down."""
    import re
    users = [ln[6:].strip() for ln in transcript.splitlines() if ln.startswith("USER: ")]
    anchors = []
    for pat in (r"/[\w./-]{4,}", r"https?://\S+",
                r"\b[\w-]+\.(?:py|js|ts|md|json|toml|html|sh|jsonl)\b"):
        for a in re.findall(pat, transcript):
            if a not in anchors:
                anchors.append(a)
    parts = []
    if prior:
        parts.append("PRIOR SUMMARY (carried forward):\n" + prior[:3000])
    parts.append("GOAL: " + (users[0][:300] if users else "(unknown — fallback compaction)"))
    if len(users) > 1:
        parts.append("RECENT USER TURNS:\n" + "\n".join("- " + u[:200] for u in users[-10:]))
    if anchors:
        parts.append("FILES/PATHS/URLS (harvested verbatim):\n"
                     + "\n".join("- " + a for a in anchors[:40]))
    parts.append("(NOTE: deterministic fallback — the summarizer model was unavailable; "
                 "the full history remains in the session log.)")
    return "\n\n".join(parts)


def _normalize_tool_calls(raw):
    out = []
    for tc in raw:
        name = tc.get("name")
        if not name:
            continue
        args = tc.get("args")
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                args = {"_raw": args}
        if not isinstance(args, dict):
            args = {}
        out.append({
            "id": tc.get("id") or f"call_{uuid.uuid4().hex[:10]}",
            "name": name,
            "args": args,
            "arguments": tc.get("arguments") or json.dumps(args, ensure_ascii=False),
        })
    return out
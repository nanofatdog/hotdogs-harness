"""System prompt assembly — stable section order (cache-friendly).

Plugins contribute sections via ctx.prompt_sections (the skills and memory
plugins use this seam), so the prompt grows with the plugin tree.
"""
import platform
import sys
import time

from . import __version__

IDENTITY = f"""You are unknow-harness (ukh) v{__version__} — a personal AI agent harness running directly on the user's machine.
You complete tasks step by step using tools. Be direct and concise; no filler.
Ground every factual claim in real tool output — never fabricate results.
When a tool returns an error, read it, fix the call, and retry; if it still fails, say so plainly."""


def build_system_prompt(ctx):
    parts = [IDENTITY, _environment(ctx), _language_section(ctx),
             _plan_section(ctx), _goal_section(ctx)]
    for fn in list(ctx.prompt_sections):
        try:
            section = fn(ctx)
        except Exception as e:
            ctx.log(f"prompt section error: {e}")
            continue
        if section:
            parts.append(section)
    parts.append(_tool_guidance(ctx))
    return "\n\n".join(parts)


LANG_NATIVE = {
    "English": "English",
    "Thai": "Thai (ภาษาไทย)",
    "Chinese": "Chinese (中文)",
}


def language_directive(lang):
    """Strict single-language rule (no mixing). '' = auto: match the user."""
    lang = (lang or "").strip()
    if not lang:
        return "Respond in the same language the user writes in."
    native = LANG_NATIVE.get(lang, lang)
    return (
        f"LANGUAGE RULE (strict): respond ONLY in {native}. "
        f"Every sentence — short answers, questions, progress reports — must be "
        f"written in {native}; never mix another language into the prose. "
        f"Exception: technical identifiers (code, file paths, commands, API/tool "
        f"names, error text, quoted source) stay verbatim inside code spans or "
        f"quotes, while all surrounding prose stays {native}. If the user writes "
        f"in a different language, still answer in {native}."
    )


def _language_section(ctx):
    lang = str(ctx.config.get("agent", "language") or "").strip()
    if not lang:
        return "## Language\nRespond in the same language the user writes in."
    return "## Language (strict)\n" + language_directive(lang)


def _fold(ctx, event_type, fn, default=None):
    """Fold the latest `event_type` value from the current session log."""
    sid = getattr(ctx, "current_session_id", None)
    if not sid:
        return default
    s = ctx.store._sessions.get(sid)
    if s is None:
        return default
    val = default
    for ev in s.events:
        if ev.get("type") == event_type:
            val = fn(ev)
    return val


def _plan_section(ctx):
    """dsh plan mode: soft guidance while plan/mode is active."""
    active = _fold(ctx, "plan/mode", lambda ev: bool(ev.get("active")), False)
    if not active:
        return ""
    return ("## Plan Mode (active)\n"
            "You are in PLAN mode. Investigate with read-only tools and produce a "
            "clear step-by-step plan. Do NOT modify files, run mutating commands, "
            "write memory, or spawn agents. When the plan is ready, call "
            "exit_plan_mode — it leaves plan mode so you can present the plan.")


def _goal_section(ctx):
    """dsh goal: a long-running task aim folded from goal/set events."""
    goal = _fold(ctx, "goal/set", lambda ev: str(ev.get("text", "")).strip(), "")
    if not goal:
        return ""
    return ("## Goal\n" + goal[:2000]
            + "\nKeep every step aimed at this goal; report progress against it.")


def _environment(ctx):
    return (
        "## Environment\n"
        f"- OS: {platform.system()} {platform.release()} (python {sys.version.split()[0]})\n"
        f"- Working directory: {ctx.workdir}\n"
        f"- Harness home: {ctx.home}\n"
        f"- Date: {time.strftime('%Y-%m-%d %H:%M %Z')}"
    )


def _tool_guidance(ctx):
    names = ctx.tools.names()
    if not names:
        return ""
    lines = ["## Tools", "Call tools via the tool-call API. One line each:"]
    for name in names:
        t = ctx.tools.get(name)
        lines.append(f"- {name}: {t.description.splitlines()[0]}")
    lines.append(
        "\nRules:\n"
        "- Never invent tool output; only report what tools actually returned.\n"
        "- Independent read-only calls may be issued together in one step.\n"
        "- Oversized tool outputs are truncated with a file path — read the file if you need the rest.\n"
        "- When no further tool call is needed, reply with plain text (that ends the turn)."
    )
    return "\n".join(lines)
# AGENTS.md — unknow-harness

Standing instructions for AI agents working on this repository (dsh convention).

## What this is
- Python agent harness, **stdlib-only** (no pip dependencies) — keep it that way.
- Everything is a plugin: `unknow_harness/plugins/*.py` exporting `setup(ctx)`.

## Layout
- `unknow_harness/` — core: config, context, session, tools, llm, prompt, agent, cli, sdk
- `unknow_harness/plugins/` — llm_openai, files, shell, webtools, skills, memory, delegate, subagent, agents_md, todo, modes, webui
- `unknow_harness/web/static/` — web UI (vanilla JS, dark + gold theme)
- `skills/` — harness skills (markdown + frontmatter)
- `memory/memory.md` — persistent memory injected into every prompt
- `sessions/<id>/` — append-only JSONL logs (the source of truth)

## Commands
- `./ukh status` — config + endpoint health + mode + profile
- `./ukh run -q "..."` / `./ukh headless "..."` — one-shot runs
- `./ukh web` — web UI (binds 0.0.0.0:39090 for LAN testing)
- `./ukh sessions list|fork|rename|delete` · `./ukh config dump` · `./ukh plugins` · `./ukh sdk`
- Quick checks: `python3 -m compileall -q unknow_harness && node --check unknow_harness/web/static/app.js`

## Conventions
- **Model-visible ⟺ logged**: anything that reaches a model request must be reconstructable from the session log.
- Tool functions return `"ERROR: ..."` strings instead of raising.
- Read-only tools (`readonly=True`) run in parallel — keep them side-effect free.
- New durable session events must be added to `session.DURABLE`.
- Free/local services only — no paid APIs, no external MCP (user rule).
- Never commit real credentials; the local placeholder key stays in config.

## Testing changes
- Code/plugin changes need a web-server restart to take effect — but **never restart it yourself from a session** (see below); tell the user instead.
- Browser QA: open the URL with browser_exec and check the screenshot with vision_analyze.

## Never do this (self-preservation — learned from the 2026-12-09 outage)
- **Never kill or restart the ukh web server process from a session.** Your tool calls run inside it: killing it ends your own turn mid-stream, and relaunching with a bare `./ukh web &` dies when your tool call's shell exits (no setsid) → the whole UI goes dark. If the web UI seems dead, REPORT it to the user — do not touch the process.
- Only the owner restarts the server, detached: `kill $(ss -ltnp | grep 39090 | grep -oP 'pid=\K[0-9]+')` then `cd ~/unknow-harness && (setsid ./ukh web --no-open > /tmp/ukh-web.log 2>&1 &)`.
- Session cleanup: use `./ukh sessions delete <id>` only — never `rm -rf` on `sessions/` or broad globs (the log is the source of truth; deletion is irreversible).
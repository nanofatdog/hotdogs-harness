# hotdogs-harness (hd)

Your own personal agent harness — Python **stdlib-only** (zero pip
dependencies), **everything-is-a-plugin**. Streaming chat, tools,
sub-agents, skills, memory, approvals — CLI + web UI, on top of any
OpenAI-compatible LLM server (llama.cpp, vLLM, LM Studio, Ollama,
DeepSeek, OpenAI…).

<p align="center">
  <img src="docs/screenshots/01-hero.png" alt="hotdogs-harness — new chat hero" width="760">
</p>

## Highlights

- **stdlib-only** — Python 3.11+ and nothing else. No pip, no node, no build step.
- **everything-is-a-plugin** — in-tree plugins plus your own `<home>/plugins/*.py`.
- **web UI** — streaming chat, model picker, per-model API keys with a
  one-click **✓ check key** button, sub-agent cards, fail-closed approvals,
  file preview, Todos + context meter, i18n (English / ไทย / 中文).
- **sub-agents** — named children, live activity relay, capacity + depth
  limits, per-child model overrides.
- **skills & self-improvement** — markdown skills, ranked discovery, and an
  agent that writes its own procedural memory (`skill_manage`).
- **durable session log** — append-only JSONL as the single source of truth;
  export, fork, rename, delete, search, summary compaction.
- **multi-surface** — CLI REPL, one-shot `run`, headless, SDK (JSON-RPC), web.

## Screenshots

<p align="center">
  <img src="docs/screenshots/02-chat.png" alt="streaming chat" width="760">
</p>
<p align="center">
  <img src="docs/screenshots/03-models.png" alt="Settings → Models: per-model API keys + check-key button" width="760">
</p>
<p align="center">
  <img src="docs/screenshots/04-subagents.png" alt="Settings → Sub-agents" width="370">
  <img src="docs/screenshots/05-provider.png" alt="Settings → Provider" width="370">
</p>

## Install

**One-liner** — clones to `~/hotdogs-harness`, links `hd` into `~/.local/bin`
(no sudo, no pip). The installer asks where the web UI should bind —
local-only (default, safe) or LAN (`0.0.0.0`):

```sh
curl -fsSL https://raw.githubusercontent.com/nanofatdog/hotdogs-harness/main/.install.sh | bash
```

…or pass the choice / auto-start the web UI right after install:

```sh
curl -fsSL https://raw.githubusercontent.com/nanofatdog/hotdogs-harness/main/.install.sh | bash -s -- --lan    # bind 0.0.0.0 (LAN)
curl -fsSL https://raw.githubusercontent.com/nanofatdog/hotdogs-harness/main/.install.sh | bash -s -- --local  # 127.0.0.1 only
curl -fsSL https://raw.githubusercontent.com/nanofatdog/hotdogs-harness/main/.install.sh | bash -s -- --web    # + start the UI
```

(`HDH_WEB_HOST=0.0.0.0` works as an environment alternative too.)

**Manual:**

```sh
git clone https://github.com/nanofatdog/hotdogs-harness.git ~/hotdogs-harness
cd ~/hotdogs-harness
cp config.example.toml config.toml    # then edit [provider]
./run.sh                              # start the web UI (LAN-ready)
```

Requirements: **Python 3.11+** (for stdlib `tomllib`). That is the whole
dependency list.

## Quick start

1. Point it at a model — edit `config.toml`:

   ```toml
   [provider]
   base_url = "http://localhost:8080/v1"   # any OpenAI-compatible server
   api_key  = "..."                        # local servers often accept anything
   model    = "your-model-id"
   ```

   or via environment: `HDH_BASE_URL` / `HDH_API_KEY` / `HDH_MODEL`.
2. `./run.sh` (or `./hd web`) → open http://127.0.0.1:3090. To let anyone on
   your LAN in, set `host = "0.0.0.0"` in config.toml `[web]` (the installer
   can pick this for you with `--lan`), then open http://<your-ip>:3090.
3. Try it: `./hd run -q "hello"` · `./hd` for the interactive REPL ·
   `./hd doctor` for a health check.

### Optional: password-protect the web UI (dsh-style)

Set a password in any of these places — empty = no login (default):

- `config.toml` → `[web] password = "..."`
- environment → `HDH_WEB_PASSWORD`
- web UI → Settings → 🛡️ Advanced → "web UI password" (applies live, no restart)

With a password set, opening the UI shows a login page; a successful login
sets an httpOnly cookie (30 days). For a one-tap LAN login you can also use
the dsh-style tokenized URL: `http://<ip>:3090/?token=<password>` — it
exchanges the token for a cookie and redirects to the clean URL.

## Design notes

Built as our own core. Concepts adopted from public agent-harness designs:

- Plugin architecture ("everything is a plugin"), append-only session log as
  the single source of truth ("model-visible means logged"), turn/step flow,
  tool pipeline events, capability seams, named profiles + operating modes,
  SDK/JSON-RPC surface, headless one-shot mode, sub-agent naming/catalog/
  capacity + depth limits, AGENTS.md instruction chain, ranked skill
  discovery + invocation policy, whole-list todo (last-write-wins),
  **fail-closed approvals with asked/decided audit pairs, permission
  presets (auto/ask/never), plan mode, /command palette, summary
  compaction with shadowed ranges, session export**
- Markdown skills with prompt index, persistent memory, multi-surface design
  (CLI + web), sub-agent delegation
- Published harness research (2026): iteration budgets + stop conditions,
  parallelize only read-only tools, truncate/offload oversized tool output,
  honest tool errors, streaming-first surfaces, protocolized runtime

## What's inside

| Piece | What it does |
|---|---|
| Plugin core (`context.py`) | services, event bus, tool registry, plugin loading (in-tree + out-of-tree `<home>/plugins/*.py`) |
| Session log (`session.py`) | append-only JSONL per session; durable events persisted, live frames broadcast; model history projected from the log; unit-safe truncation |
| Agent loop (`agent.py`) | turn → step* → turn/end; iteration budget; cancellation; parallel read-only tools |
| LLM adapter (`llm.py`, plugin `llm_openai`) | any OpenAI-compatible server; SSE streaming; tool-call delta assembly; retry + non-stream fallback; **`reasoning_content` capture** (model thinking streamed live + stored durable) and **`reasoning_effort`** (think level) with an HTTP-400 fallback chain |
| Workspaces (`plugins/workspaces.py`, v0.7.5 — dsh parity) | Workspace-folder management: registry `<home>/workspaces.json` (atomic tmp+rename, thread lock); create resolves-or-registers (mkdir -p parents), rename (unique titles), **delete = unregister only** (never deletes folder/sessions); configured workdir auto-registered as default. Sessions bind via **cwd**: `session/created` carries cwd, `Session.cwd` property, session list rows carry cwd → sidebar 📁 section groups sessions per workspace (row = title + session count + missing-dir ⚠, click = filter session list, ✎ rename / 🗑 unregister / ＋ register; badge 📁 on non-default sessions). Agent tools resolve against the **session cwd** (`ctx.cwd()` set per turn by the agent loop): terminal default cwd (+ `cwd` override param), files relative resolve, skills discovery + AGENTS.md project root follow the workspace. Files-tab roots include registered workspace paths. API: GET/POST `/api/workspaces`, POST `/<id>/rename`, POST `/<id>/delete`, POST `/api/sessions {cwd}` (400 if not a dir). Tool `workspaces` (list/create/rename/delete) — agent can manage folders too |
| Tools | `read_file` `write_file` `patch_file` `list_dir` `search_files` `terminal` (foreground + **background=true** detach, session-cwd default) `processes` (list/poll/kill bg procs) `web_search` `web_extract` `list_skills` `view_skill` `memory` `session_search` (search all past session logs) `workspaces` (dsh parity — workspace folder management) `delegate_task` `spawn_subagent` `list_subagents` `todo_write` `ask_user_question` |
| Subagents (`plugins/subagent.py`) | named child agents (auto `agent-N` or explicit kebab-case name), own session + step budget, `subagents.max_parallel` capacity + `max_depth` limit, durable `subagent/start`/`subagent/end` events in the parent log, `list_subagents` tree view (dsh-style catalog), **live activity relay (v0.7.7): child tool calls + final-message preview stream into the parent chat as a live-only `subagent/activity` feed inside the sub-agent card (dsh "coordinating subagents…" parity), duration on completion, parent cancel propagates to the child. **v0.7.8 (dsh ui-subagent parity): agent-spawned subagent chats are omitted from the sidebar — a 🤖N trigger in the topbar opens a dropdown catalog tree of the current session's subagents (status dot + indent per depth, click a row to open the child); deleting a session cascades to ALL its subagent descendants (confirm text warns). **v0.7.9: Settings → 🧩 Sub-agents pane (max parallel 1–16, max depth 1–4, allowed-models checkboxes from the registry) + spawn_subagent/delegate_task accept a `model` param restricted to the allowlist — empty allowlist = main model only; per-child model applied via thread-safe per-call LLM overrides (model/base_url/key)** |
| AGENTS.md (`plugins/agents_md.py`) | standing instructions injected into every prompt: `<project>/AGENTS.md` (nearest `.git` ancestor, else workdir) + `<home>/AGENTS.md`, budgeted per file (`agent.instructions_max_chars`) |
| Todo (`plugins/todo.py`) | `todo_write` replaces the whole list (pending/in_progress/completed), stored as one durable `todo/write` event |
| Approvals (`agent.py` + `plugins/webui.py`) | dsh user-approval seam, **fail closed**: policy `auto`/`ask`/`never`; mutating tools in `ask` raise a durable `approval/asked` → UI card (Allow once / Reject) → `approval/decided` pair; no answerer → `unavailable` (blocked); cancel withdraws pending; per-session policy via topbar selector or `/policy` |
| Ask-user questions (`plugins/askuser.py`, v0.7.2) | dsh tool-ask-user port: model calls `ask_user_question` (questions[] — id/question/header/options/multi_select) → durable `ask/pending` → chat card styled like dsh QuestionComposer — numbered option rows (checkbox rows when multi_select), `(Recommended)`/`(แนะนำ)` suffix → gold แนะนำ badge + stripped from the submitted value, recommendation pre-selected, ✎ inline custom row, ข้าม/ส่งคำตอบ footer, 1-9 quick pick, Enter submits → tool **blocks** until `POST /api/sessions/<id>/answer` → answers return as an ordinary tool result (`ask/answered` pair); timeout via `agent.ask_timeout` (default 1800s, 0 = wait forever — dsh legacy mode) → `ask/timedout`; cancel withdraws pending questions (cancelled answer); headless (no UI listener) → ERROR string so the agent proceeds instead of hanging |
| Commands (`plugins/commands.py`) | `/`-palette in the composer (dsh commands): run without sending a model message — `/help` `/plan` `/goal` `/policy` `/mode` `/compact` `/export`; durable `command/run` events |
| Plan mode | soft guidance (dsh plan-mode): `/plan` adds a prompt section ("investigate and plan, no mutations") + PLAN badge; `exit_plan_mode` tool flips it back |
| Compaction (`agent.py run_compaction`, v0.7.6) | **trigger**: weighted token estimate (history + system prompt; Thai/CJK ≈1 token/char, ASCII ≈1/4) **or REAL provider prompt_tokens** (captured via `stream_options.include_usage`) ≥ the ratio (0.75 when window <512K, else 0.50 — override `compaction.threshold_percent`, **configurable in Settings → Agent pane: "auto-compact trigger %" field** — 0 = auto ratio, manual 5–95 step 5, server-validated (0 or 0.05–0.95 else 400), persisted to config.toml, 📊 Context tab shows the effective trigger), or `compaction.max_events` durable events. **quality**: CHAINED summaries (prior summary folded into the new transcript — repeated compactions never lose facts), STRUCTURED output (GOAL/DECISIONS/FILES/CODE/RESULTS/OPEN TASKS/PREFERENCES, exact identifiers verbatim, conversation language), 1 retry + **deterministic fallback summary** (harvested paths/URLs/user turns, no LLM) + **600s anti-thrash cooldown** when the summarizer fails, **lean-tail pruning** (old tool results >1500 chars outside the newest 6 → stub in projection, log keeps all); last `keep_user_turns` user turns kept verbatim; log keeps everything (shadow projection only — nothing deleted). Manual `/compact` or API; 📊 sidebar shows estimate + real usage % + trigger + compaction status |
| Export | `GET /api/sessions/<id>/export` — ndjson download of the durable log (audit trail) |
| Skills (`skills/*.md`) | dsh-style ranked discovery (`.agents/skills` > `skills` > custom dirs > `~/skills`), kebab-case identity, `when_to_use`, `disable-model-invocation` / `user-invocable` policy; catalog in prompt, full text via `view_skill`; bundled: `extending-hd`, `llm-wiki` (Karpathy interlinked-markdown KB — ingest/query/lint workflow), **+ 85 Claude-BugHunter skills** (CC BY 4.0 by Sachin Sharma — bug-hunt/red-team knowledge; descriptions shortened for catalog budget, originals in `description_full`; source in `vendor/claude-bughunter/`, rules in `NOTICE-claude-bughunter.md`; authorized-targets-only) |
| Self-improvement loop (v0.7.6) | `skill_manage` tool — the agent writes its own procedural memory: create/patch/write_file/remove_file/delete skills into `<project>/.agents/skills/<name>/` (top rank — learned skills override bundled ones by name; bundled/vendor skills are never touched). Enforced: kebab-case name ≤64, description ≤60 chars ("Use when <trigger>. <behavior>."), unique-match patch, path-escape-safe supporting files. A **Learning & memory** prompt section teaches the loop: memory tool = durable FACTS (budgeted, declarative), skill_manage = durable PROCEDURES (save lessons after hard/iterative work or user corrections — imperative rule + why, patch don't duplicate), session_search = recall, never secrets in either store. Live-E2E proven: agent created a skill via the tool and self-verified it with view_skill |
| Language control (v0.7.6) | Settings → 🌐 **ภาษา (language)**: auto (match user) / English / ไทย (Thai) / 中文 (Chinese). Strict **no-mixing** rule injected as a dedicated `## Language (strict)` prompt section: every sentence in the chosen language; technical identifiers (code/paths/commands/API names/error text) stay verbatim inside code spans only; answers in the chosen language even if the user writes otherwise. Server-side whitelist + normalization (ไทย/th/ไทย/eng/en/中文/zh/จีน → canonical; anything else → 400); persisted to config.toml; applies per-turn (mid-session switches take effect next turn). **UI i18n**: the whole web UI (~120 strings — hero, composer placeholder, tooltips, settings labels/options, right-bar tabs, status dots, toasts, prompts/confirms, empty states) switches language via `i18n.js` (en/th/zh dictionaries + `data-i18n*` attributes + `uiT()` for dynamic strings); UI language = the same setting (auto → browser language); language names stay in their own language; saving settings re-applies the UI instantly. Live-E2E: agent replies pure Thai/English/Chinese (no mixing) + UI chrome verified in all 3 languages + auto |
| Memory (v0.7.3) | Two stores: `memory/MEMORY.md` (agent notes) + `memory/USER.md` (user profile) — BOTH injected into every prompt; ONE `memory` tool with atomic ops `[{action: add|patch|remove, content?, old_text?}]` per target — all-or-nothing batch; per-store char budget (`[memory] budget_chars`, default 2000; over-budget batch rejected with current content shown → agent removes/shortens stale entries instead of losing data); declarative-fact guidance baked into the tool description; old single-file `memory/memory.md` auto-migrated (original kept as `.bak`); UI: Memory modal = two textareas (🧠/👤) + live x/budget counters |
| Web window (`hd web`) | streaming chat (SSE), session sidebar with ✎/⑂/🗑 + **tabs (Chats/Files/Agents)** + **status dot per session (v0.7.2, dsh session-status): 🔵 running (pulse) / 🟡 waiting-for-question / ⚪ idle — 5s poll, `/api/sessions` carries `status`** + **copy session ID 📋 (v0.7.2: on every row + topbar button next to current session; clipboard API with execCommand fallback for plain-http LAN)** , per-tool rich result cards, markdown assistant messages with images, **file upload (📎 + drag & drop)**, **@file mention picker**, file browser + **preview in right-sidebar pane (no pop-up)**, subagent cards + tree panel, **model picker + think-level selector (topbar) + collapsible 🧠 "model thinking" card (live + replayable)**, Settings modal — dark gold theme, port 39090 |
| CLI (`hd`) | REPL, one-shot `run`/`headless`, `web`, `sdk`, `sessions`, `config`, `profiles`, `plugins`, `skills`, `status` |
| Named profiles | `--profile NAME` → overlay `<home>/profiles/NAME/config.toml` + isolated sessions/skills/memory (dsh-style) |
| Operating modes | `--mode standard\|minimal\|creative` — tool filtering + temperature; live-switchable from Web Settings |
| Session management | fork / rename / delete — CLI, Web UI buttons, and API; fork inherits cwd + durable history |
| Subsession lineage (v0.7.5) | dsh SubagentHeaderLineage parity: session rows carry parent/sub_name/origin(fork\|subagent)/depth → child rows indented with "↳ ย่อยของ \<parent\>" or "⑑ fork จาก \<parent\>" (click → open parent), parents show 🌿N badge, session header shows lineage, Agents tab roots at the top ancestor and highlights "← ตัวคุณอยู่ตรงนี้". **v0.7.8: agent-spawned subsessions leave the sidebar (forks stay) — they live in the topbar 🤖 catalog; 🗑 delete cascades through the whole subagent tree** |
| Workspace pill (v0.7.5) | 📁 selector in the composer accessories (next to model/think): pick which workspace new chats are created in — selection persists (localStorage `hdh-ws-active`, restored on boot, validated against the registry) and stays in sync both ways with sidebar row clicks (click row = filter list + set pill; pill "ทั้งหมด" = clear). ＋ button next to the pill registers a new folder as a workspace straight from the new-chat page (server mkdir -p, then auto-selected) |
| Settings | Web Settings modal (v0.7: dsh-style **section rail** — ⚙️ Provider / 🤖 Agent / 📦 Models / 🛡️ Advanced; rail = vertical on desktop, horizontal strip <768px; scrollable pane + sticky header/footer; **fixed size 920×800** = min(920, vw−48) × min(800, vh−48), dsh measured 824×800). Live-applied + saved to config.toml |
| New chat hero + composer accessories (v0.7) | Empty session → centered composer card (dsh New Session pattern): ⚡ logo + title + hint, pill selectors (model/think) inside the composer (moved out of topbar — dsh InputBar accessory pattern); same textarea node repositions, never remounts; first message → normal chat layout. Bigger composer: card max 860px, input min-height 64px (hero) / 38px (normal), auto-grow cap 240px |
| Model registry & discovery (v0.7) | `[[models]]` registry in config.toml + Settings UI: add/remove models, **search models from any provider URL** (GET {base}/models → {origin}/v1/models fallback, dsh listing seam), registry-aware select switches provider live; **per-model context_window + max_tokens** overrides (caps inputs on each registry row). **v0.7.9 (dsh per-request credential parity): per-model API separation — each row carries its own base_url + api_key (password inputs, keys stay in config.toml; API responses expose only an `api_key_set` flag, never the key); update-mode edits entries in place; discovery +Add carries the search key. **v0.8.0 (dsh ui-settings-models + inputModalities parity): dsh-style model editor — row badges (🔑 key set/unset, 🖼️ vision), ✎ opens one editor card at a time (name, provider URL, API key with show/hide eye + autocomplete=new-password, context window, max tokens, reads-images checkbox), inline validation (printable-ASCII key, NAME=value refusal); per-model VISION: `input_modalities = "text,image"` makes uploaded images go to the model as image_url data-URL blocks (≤4 imgs, ≤5MB each, wire-only — history stays text); non-vision/unlisted models get an honest note instead |
| Right sidebar (v0.7) | dsh `ui-sidebar-right` pattern (dsh column measured **351px** — hd matches): ◨ toggle in topbar (persisted in localStorage) — labeled tabs 📋 Todos (todo/write + progress bar) · 📁 files: **Workspace browser** (drill into project dirs dsh-style, ⬆ up, click = preview in 👁 pane) + uploads/outputs · 👁 **Preview pane** (dsh documentpreview — every file/image/media open renders here, **no pop-ups**: header = icon + filename + **@ insert** + **✕ close**, path line, body = image / **video `<video controls>`** / **audio `<audio controls>`** / text `<pre>` / download link; **remote http(s)/data URLs** supported; `previewFile()` auto-opens the sidebar and switches to this tab; **chat images are clickable** (md-img carries data-path → pane, gold hover ring; tool-card images too) and **inline clips render as `<video controls>`** (md-video, not a broken img); attachment chips, file tree, workspace browser, markdown links all route here; modals now serve skills/memory only) · 📊 context estimate (real provider ctx when auto) · ℹ️ session info + approval audit + compaction; **⛶ Fullscreen** (dsh Fullscreen — covers the viewport, persisted); **drag-resize both columns** (dsh DragHandle port — 6px handles on the sidebar edges, gold on hover/drag: rightbar clamped **300px..min(70% frame, frame−sidebar−400)** (dsh RIGHTBAR_MIN/MAX_RATIO/CENTER_MIN), left sidebar **240..420px**; rAF-throttled live update, widths persisted `hdh-rightbar-w`/`hdh-sidebar-w` + restored on boot (clamped), **dblclick = reset** to 351/250, handle hidden in fullscreen); session-scoped, refreshes on selectSession + turn/end. **Lazy new chat**: no server session until first send/command — list stays free of empty chats |
| Chat window (v0.7) | dsh mainPanel pattern: main column = windowed surface (8px margin, 12px radius, panel bg, border); topbar shows the **session title** (not the raw id) like dsh's window header; composer = dsh composerSeat card |
| SDK surface | `hd sdk` — JSON-RPC 2.0 over stdio (protocolized runtime for editors/orchestrators) |
| `hd doctor` (v0.7, rea port) | Typed health check — config / provider `/health` (reports the REAL `max_context`) / model-in-listing / capacity resolution (auto vs explicit) / sessions / plugins+tools / webui; classifications healthy·config_drift·missing_dependency·runtime_failure; exit 1 on failures |
| Context protection | tool output > limit → truncated + offloaded to `sessions/<id>/outputs/` (readable via `read_file`); truncation notice carries a rea-style token window ("showing first ~X of ~Y tokens") |
| Homes | `--home DIR` or `HDH_HOME` → isolated config/sessions/skills/memory |

## Quick start

```bash
cd ~/hotdogs-harness
./hd status                 # config + endpoint health check
./hd run -q "list the files in ~/hotdogs-harness"
./hd                       # interactive REPL
./hd web                   # web UI — currently http://localhost:39090 (config.toml binds 0.0.0.0)
```

Point it at any OpenAI-compatible server (edit `config.toml [provider]`,
or env `HDH_BASE_URL` / `HDH_API_KEY` / `HDH_MODEL`):

```bash
HDH_BASE_URL=http://localhost:8080/v1 HDH_API_KEY=*** HDH_MODEL=<model-id> ./hd
```

## CLI (dsh-style usage)

```
hd                              interactive chat (REPL: /new /sessions /resume /rename /skills /exit)
hd chat --continue|--resume ID  resume a session
hd run -q "..."                 one-shot (tool trace on stderr, answer on stdout)
hd headless "..."               one-shot, dsh-headless style (positional query)
hd web [--port N] [--no-open]   web UI (Settings modal, session ✎/⑂/🗑)
hd sdk                          JSON-RPC 2.0 server over stdio
hd sessions list                list sessions
hd sessions fork ID [--at SEQ]  copy durable events into a new session
hd sessions rename ID "title"   set a session title
hd sessions delete ID           delete a session (refuses when busy)
hd config dump                  effective config as TOML (+ loaded plugins/tools)
hd profiles                     list named profiles
hd plugins                      plugins + tools (marks mode-disabled ones)
hd skills                       list skills
hd status                       config + endpoint health + mode + profile
hd --profile NAME ...           run under a named profile
hd --mode minimal|creative ...  run under an operating mode
```

## Profiles & modes

Profiles are named overlay homes under `<home>/profiles/<name>/` with their
own `config.toml` (layered over the base config), sessions, skills and
memory — like dsh's `$DSH_HOME/profiles/<name>`:

```bash
mkdir -p profiles/work
printf '[agent]\nmode = "creative"\n' > profiles/work/config.toml
hd --profile work web --port 39191
```

Modes change capability + sampling: `standard` (all tools), `minimal` (core
tools only: files/shell/skills/memory/todo/subagent-list — web/delegate/
spawn disabled), `creative` (all tools + temperature ≥ 0.9). Set via
`--mode`, `config.toml [agent] mode`, or the Web Settings modal (applies
live, no restart).

## Web UI (dsh-style surface)

The web window mirrors dsh's interaction model in our own vanilla JS:

- **Sidebar tabs** — Chats (session list with rename/fork/delete), Files
  (workspace file browser, lazy-expand, click → preview modal with
  text/image rendering + "insert @" button), Agents (live sub-agent tree of
  the current session; click a child to open its conversation)
- **Close files & images everywhere** (dsh FileCard ✕ / panel-close pattern) —
  every previewed file is tracked in the sidebar Files tab under "เปิดแล้ว"
  with a ✕ that closes the preview and removes it; images in chat and in
  read_file tool cards get a ✕ overlay that hides them (click the placeholder
  to reopen); staged attachment chips have ✕ to drop them before sending
- **Rich tool cards** — per-tool rendering like dsh toolviews: terminal
  shows command + output, todo_write renders a ✅/⬜ checklist with done
  count, spawn_subagent/delegate get dedicated cards,
  read_file on an image renders the image inline, search shows match
  counts; generic JSON fallback for the rest
- **Markdown chat** — assistant messages render code blocks, inline code,
  bold/italic, headings, lists, quotes, links and images (local paths are
  served through `/api/file`)
- **File/clip links in chat (dsh fileMentions parity)** — bare http(s) URLs in
  assistant prose become `<a target="_blank" rel="noopener noreferrer">` anchors
  (new tab; trailing sentence punctuation excluded; URLs in code blocks stay
  plain; inline-code URLs become anchors — dsh rule; markdown `](url)`
  destinations are never double-processed). Bare file paths
  (`/path/to/clip.mp4`, `./out.png`) become clickable chips with
  type icons (🎬 video / 🖼️ image / 🎵 audio / 📄 other) → click opens the
  right-sidebar preview pane (video/audio players, image, text); markdown local
  links `[label](/path)` render as chips too; http(s)/mailto/data links stay
  anchors; tokens inside an anchor stay inert (dsh rule — no nested buttons);
  inline-code paths become chips (dsh parity). **Short names**: URL anchors show
  the hostname (full URL on hover), file chips show the basename (full path on
  hover); link color = soft blue `--link #8fbcd9` (anchors + chips). **Path
  resolution**: relative paths resolve against workdir, repo root, and the skill
  roots (`.agents/skills`, `skills`, vendor bundle, custom dirs, `~/skills`) —
  skill refs like `offensive-osint/references/x.md` open directly; OS home (~)
  is served when `[webui] serve_home = true` (default) — sensitive dirs
  (.ssh/.gnupg/.aws/.kube/.vault/.docker/.minikube/.gem/.subversion) are always
  blocked (404).
- **File upload** — 📎 button or drag & drop anywhere (dsh DropOverlay
  style); files are base64-POSTed to `/api/upload`, stored under
  `uploads/<session>/`, shown as chips, and referenced in the agent input
- **@file references** — type `@` in the composer for a live file search
  picker (dsh FileReference style); picked paths render as clickable chips
  that open the preview modal
- **Subagent display** — `subagent/start`/`end` events render live cards
  (name, label, running → completed status, report summary); click to jump
  into the child's session
- **File serving** — `GET /api/file?path=` serves files under workdir/home
  with path-traversal guards (10 MB cap); `GET /api/files?dir=` lists
  directories; `GET /api/files/search?q=` powers the picker

## Approvals (dsh user-approval seam — fail closed)

Mutating tools (`terminal`, `write_file`, `patch_file`, …) pass through an
approval gate. Policy (per session, topbar selector or `/policy` command):

- `auto` — everything runs (default; no human in the loop)
- `ask` — mutating tools raise a durable `approval/asked` event; the Web UI
  shows a card with **Allow once** / **Reject**; the decision is logged as a
  paired `approval/decided` (same `request_id`). No answerer within the
  timeout → `unavailable` → the call is **blocked** (fail closed, dsh rule).
  Cancelling the session withdraws pending requests as `cancelled`.
- `never` — deterministic rejection with a full audit pair, no prompt.

Read-only tools are never gated. Every decision is part of the session log
(export it via `/export` for an audit trail).

```toml
[approvals]
policy = "auto"   # default for new sessions
timeout = 300     # seconds an "ask" waits for an answerer
```

## Commands & plan mode

Type `/` in the composer for the command palette (runs without a model
message): `/help`, `/plan [off]`, `/goal <text>`, `/policy <auto|ask|never>`,
`/mode <standard|minimal|creative>`, `/compact`, `/export`. Plan mode injects
a "investigate and plan, no mutations" section into the prompt and shows a
PLAN badge; the agent exits it with the `exit_plan_mode` tool.

## Compaction (v0.7.6)

Long sessions are summarized: `run_compaction` writes a durable
`compaction/summary` (the log keeps everything; only the **projection** sent
to the model changes) — summary of earlier turns + the last
`compaction.keep_user_turns` user turns kept verbatim.

**Triggers** (checked at every turn start, `_auto_compact`):
- weighted token estimate of the projected history **+ system prompt**
  (non-ASCII Thai/CJK ≈ 1 token/char, ASCII ≈ 1/4 — chars÷4 badly underestimates Thai)
  **or the real `prompt_tokens`** from the last provider response (captured with
  `stream_options.include_usage`; persisted in session meta) — whichever is higher,
  at the **ratio**: 0.75 of the context window when <512K (our 262K model →
  ~196,608 tokens), 0.50 when ≥512K — override with `compaction.threshold_percent`
- or durable event count ≥ `compaction.max_events`

**Quality guarantees:**
- **Chained**: a prior summary is folded into the new transcript ("PRIOR SUMMARY"
  section) — repeated compactions carry earlier facts forward, nothing is dropped
- **Structured**: GOAL / DECISIONS / FILES-PATHS-URLS / CODE-COMMANDS / RESULTS /
  OPEN TASKS / PREFERENCES; exact identifiers (paths, numbers, errors) verbatim;
  written in the conversation's language; max 900 words
- **Deterministic fallback**: when the summarizer LLM fails after the retry, a
  structured extraction (prior summary + user turns + harvested paths/URLs/files)
  is used instead — compaction never fully fails
- **Anti-thrash cooldown**: a failed summarization sets a 600s cooldown so a dead
  provider isn't hammered every turn (manual `/compact` bypasses it)
- **Lean-tail pruning**: old tool results (>1500 chars, outside the newest 6) are
  demoted to one-line stubs in the projection — the log keeps the full content
- **Archive**: shadowed events remain in the log forever (export/inspect anytime)

Manual: `/compact` or `POST /api/sessions/<id>/compact`. The 📊 Context sidebar tab
shows: estimate (history+system), **real provider tokens %**, the trigger threshold,
and compaction status (count / last summary size / shadowed events).

```toml
[compaction]
max_events = 120
keep_user_turns = 6
```

## Thinking display & model picker (v0.6)

- **Live thinking**: when the model emits `reasoning_content` (Qwen3-style think
  models on llama.cpp/vLLM), the UI shows a 💭 "กำลังคิด…" indicator, then a
  collapsible 🧠 **model thinking** card that streams in live
  (`assistant/reasoning_delta`) and is stored durable (`assistant/reasoning`) —
  click the header to open/close, and it replays with the session history.
  Reasoning is **never sent back to the model** (projection skips it).
- **Think level**: topbar selector `คิด: auto/none/minimal/low/medium/high/xhigh/max`
  → sent as `reasoning_effort`; `auto` omits the parameter (server default —
  think-by-default models still show thinking), `none`/`off` sends
  `reasoning_effort="none"` (explicitly disables thinking). Verified wire
  matrix on a llama.cpp server: none/minimal → no reasoning, high/xhigh/max →
  reasoning present. If the backend rejects a level (HTTP 400), the adapter
  drops it and retries — never errors out.
- **Model picker**: topbar model dropdown lists models live from the provider
  (`GET /api/models` → provider `/v1/models`); switching applies instantly
  (live adapter swap + config.toml save) — dsh-style "Select model".
- CLI: REPL streams thinking dimmed to stderr (`💭 thinking: …`); `hd run`
  prints `💭 model reasoned N chars`.

## Model registry & discovery (v0.7)

- **Registry**: `[[models]]` entries in config.toml — `{id, name?, base_url?, api_key?}`.
  Settings → "Model registry & discovery" lists them with **Use** (switch + apply)
  and **✕** (remove). TOML written as real array-of-tables (dump_toml supports it).
- **Per-model API (v0.7.9 — dsh llm-pi-ai per-request credential parity)**: every registry row has its
  own provider-URL + api-key inputs (key field password-type; stored only in config.toml — GET responses
  return `api_key_set: true/false`, never the key). Blank base_url = default provider, blank key = keep
  current. **Use** applies the entry's base_url+key to the live provider (select is registry-aware).
  Discovery **+ Add** carries the key you searched with, so a found model keeps its own credentials.
  Sub-agents can be restricted to allowed models (Settings → 🧩 Sub-agents) — a child spawned with an
  allowed model gets per-call overrides (its own model/base_url/key) without touching the parent session.
- **v0.8.1 enforcement (dsh `modelSelection` + `defaultModel` parity)**: an explicit child model must be
  in the allowed list; with an EMPTY list only the current main model may be requested (dsh parity —
  selection disabled means parent-model-only, not a hard error for the main model). The new **default
  model** field (Settings → 🧩 Sub-agents) replaces parent inheritance for children spawned without an
  explicit choice (read per spawn — edits apply to the next delegation). Credential bleed closed: an
  entry with its own provider URL but no key gives the child an explicit NO-KEY route (it never inherits
  the main provider key onto a foreign endpoint); entries without a URL keep inheriting the provider
  route (base + key).
- **v0.8.2 API-key check button**: Settings → 🧩 Models gains a **check key** button on the provider
  card and on every model editor row. It probes `GET {base}/models` with the entry's Bearer key
  (explicit typed key wins, then stored entry key, then provider key for the same endpoint) and shows
  ✓ accepted (+ model count) or ✗ rejected/HTTP status/unreachable. The key is never echoed back or
  logged; no-key entries report "no API key set" instead of inheriting another endpoint's key. Editor
  saves now require a non-empty name (prevents silently nameless registry rows).
- **Per-model vision (v0.8.0 — dsh `inputModalities` port)**: registry entries carry `input_modalities`
  (`"text"` default, or `"text,image"`). When the EFFECTIVE model (main or a sub-agent child override)
  declares `image`, uploaded image attachments are converted at wire time into OpenAI multimodal
  content blocks (`image_url` with `data:<mime>;base64,…`), capped at 4 images / 5MB each per request —
  the session log stays text-only, conversion is per-request and never mutates history. Unlisted models
  are text-only (dsh advisory-catalog semantics); a non-vision model receiving image attachments gets an
  honest `[note: model does not read images…]` instead of silently dropping them. E2E-proven against a
  capturing fake provider: real request payload carried the multimodal blocks + data URL + original text.
- **Editor (v0.8.0)**: each registry row expands into a dsh-style editor card (one at a time): name,
  provider URL, API key (password field, 👁 show/hide, `autocomplete="new-password"`, blank = keep),
  context window, max tokens, and the reads-images checkbox. Key validation mirrors dsh: trimmed,
  printable ASCII `[\x21-\x7E]`, NAME=value environment lines refused — client-side inline errors +
  server-side 400s. **v0.8.1**: capacity chips (ctx / max tokens) on rows, a ⚠ advisory badge when an entry carries its own key but no provider URL (the key would be sent to the DEFAULT endpoint — 401 trap), a clear-stored-key checkbox in the editor, and a race-safe subagent model list (no doubled checkbox rows).
- **Discovery from URL**: paste any provider URL → 🔍 ค้นหา → `GET {base}/models`
  with fallback to `{origin}/v1/models` (dsh listing seam, Bearer key optional —
  defaults to the configured provider key). Each found model gets **+ Add**
  (registry only) or **Use** (switch provider+model instantly).
- **Registry-aware select**: selecting a registry model also switches
  `provider.base_url` (and `api_key` when the entry carries one) — live-applied
  to the LLM adapter and saved; the topbar dropdown = current + live + registry
  and refreshes immediately after add/remove/select.
- **New chat hero (dsh New Session pattern)**: empty session → `main.hero` —
  messages hidden, composer-wrap flex-centers: ⚡ logo + title + hint, then the
  composer card (max 720px, rounded + shadow) with pill selectors (model/think)
  in `.composer-acc` above the input. The textarea is the SAME node repositioned
  (no remount — draft survives). `updateHero()` via MutationObserver + `deferHero`
  300ms so old-session replay never flashes the hero; first user/message → hero off.
  Topbar keeps status only (session id / model badge / plan / policy / status).
- **Settings modal (dsh SettingsRoot pattern)**: section nav rail instead of one
  long vertical form — ⚙️ Provider (base_url/model/key) · 🤖 Agent (temperature/
  mode/think_level/max_steps) · 📦 Models (registry + discovery) · 🛡️ Advanced
  (approval policy auto/ask/never + timeout, compaction max_events +
  keep_user_turns). Modal = flex column, max-height 86vh, pane scrolls, header
  (title + ✕) and footer (Save/Close) sticky; rail vertical ≥768px, horizontal
  strip below. Reopen resets to Provider; Save collects every pane (hidden
  included) and auto-closes after 900ms.
- API: `GET /api/models` (live+registry+current+base_url) · `POST /api/models/discover`
  `{base_url, api_key?}` · `POST /api/models` `{id, name?, base_url?}` (add/update) ·
  `POST /api/models/remove` `{id}` · `POST /api/models/select` `{id, base_url?}`.
- Config note: the registry is a TOP-LEVEL list — use `Config.get_top/set_top`
  (`get(section,key)` is for section values).

## Subagents

`spawn_subagent` runs a named child agent with its own session log and step
budget, and returns its final report. Names are kebab-case (auto `agent-N`
when omitted; `lead` is reserved for the root). Limits from `config.toml`:

```toml
[subagents]
max_parallel = 4   # concurrent activations
max_depth = 2      # delegation depth (lead=0, child=1, grandchild=2)
```

The parent log records durable `subagent/start` + `subagent/end` events;
`list_subagents` prints the tree with per-member activity. Child sessions
carry `meta.json` (name/parent/depth/status/summary) so the catalog survives
restarts. `delegate_task` remains for simple anonymous delegation.

## AGENTS.md

Put standing instructions in `AGENTS.md` — the harness injects the project
one (nearest `.git` ancestor, else the workdir) and the harness-global one
(`<home>/AGENTS.md`) into every system prompt, each budgeted by
`agent.instructions_max_chars` (default 12000). This repo ships one as an
example.

## Sessions

Every conversation is an append-only JSONL log (`sessions/<id>/`). Manage
from any surface — CLI (`hd sessions ...`), Web UI (✎/⑂/🗑 on each row),
or API (`POST /api/sessions/<id>/fork|rename|delete`).

## SDK (JSON-RPC over stdio)

`hd sdk` is the protocolized-runtime seam for editors and orchestrators:

```json
{"jsonrpc":"2.0","id":1,"method":"initialize"}
{"jsonrpc":"2.0","id":2,"method":"session.send","params":{"text":"..."}}
```

Results come back on the request id; progress arrives as
`notifications/event`. Methods: `initialize`, `session.create/list/history/
send/cancel/fork`, `tools.list`, `config.get`, `shutdown`.

## Write a plugin

See `skills/extending-hd.md` (the agent can load it with `view_skill`).
Short version: a plugin is a module with `setup(ctx)`; register tools with
`ctx.tools.register(Tool(...))`, contribute prompt sections with
`ctx.prompt_sections.append(fn)`, share state with `ctx.register_service`.

## Safety notes

- Currently binds `0.0.0.0:39090` (config.toml) so other LAN machines can test —
  anyone on the network can drive the agent (shell access), no auth yet.
  Set `host = "127.0.0.1"` to go back to local-only.
- `terminal` runs real shell commands on your machine (that's the point);
  everything is logged to the session transcript.
- Approval gates exist (see above) but the default policy is `auto` — set
  `ask` (topbar 🔐) when a human should confirm mutations. Don't expose the
  port to untrusted networks without adding auth first.

## Model capacity: context window + max tokens (v0.7)

dsh model-row capacity fields ported (`contextWindow` + `maxTokens` per model):
- **Where to set**: Settings → 🤖 Agent pane = global fallback (`context_window`, `max_tokens`;
  0 = auto/provider default) · Settings → 📦 Models pane = per-model overrides (ctx/maxTok caps
  inputs on each registry row, saved on change to the `[[models]]` entry).
- **Resolution** (`Config.model_capacity()`): registry entry for the current model (id match,
  base_url must match when set) wins → else agent globals → else **dsh-style auto**:
  `auto_context_window(base_url)` fetches the provider's real context (llama.cpp
  `GET {origin}/health` → `max_context`, no auth; cached 1h per base_url — llama.cpp servers report
  262,144) and the auto output cap = `min(256_000, max(4096, ctx//4))` (dsh's
  DEFAULT_MAX_TOKENS = 256_000 for its 1M-context models, scaled to the real local ctx).
- **Use**: max_tokens is sent in the chat-completions payload (verified accepted by
  llama.cpp locally — throwaway turn returned a capped answer); context_window drives
  token-based auto-compaction (ratio trigger — weighted estimate + real provider
  usage, see the Compaction section — plus the event-count backstop) and the right-sidebar
  📊 Context meter reference — with auto-resolution the meter shows the REAL provider context.
- **API**: GET /api/settings += context_window/max_tokens · POST validates ranges
  (ctx 0–10,000,000; max_tokens 0–1,000,000 → 400) · GET /api/models returns resolved
  context_window/max_tokens · POST /api/models accepts caps per entry.

## Right sidebar + lazy new chat (v0.7)

- **Right sidebar (dsh `ui-sidebar-right` pattern)**: `◨` toggle in the topbar; open/tab state
  persisted in localStorage (`hdh-rightbar`, `hdh-rightbar-tab`). Four session-scoped tabs — all
  client-side reads of the session log (no new endpoints):
  - 📋 **Todos** — last `todo/write` event (whole-list replacement), ✅/🔄/⬜ marks + progress bar.
  - 📁 **Files** — `uploads/<sid>` + `sessions/<sid>/outputs` via `/api/files?dir=`; click = preview.
  - 📊 **Context** — estimate `~tokens = chars ÷ 4` over user/assistant/reasoning/tool events,
    bar vs a 128k reference; event/turn/tool counts.
  - ℹ️ **Session** — ID, created/updated (event ts), model, base_url, approval policy, tool events,
    approval audit (`approval/asked` + `approval/decided` pairs; latest decisions with ok/no badges),
    compaction events.
  Refreshes on `selectSession` + `turn/end` while open (`rbHistory` cache, forced re-fetch).
- **Lazy new chat**: `#btn-new` is UI-only (`sid = null`, hero on, old SSE closed) — the server
  session is created on first send/command via `ensureSession()`, so the session list never fills
  with empty chats. `send()` and `runCommand()` call `ensureSession()` when `sid` is null.

## Roadmap

- desktop app packaging (Electron/Tauri wrapper around the web surface)
- browser-automation tool plugin
- MCP server + full ACP surface (SDK JSON-RPC exists; MCP/ACP next)
- sandboxing for write + shell tools (approval gate exists; sandbox next)
- inter-agent messaging/teams
- credential pools + provider rotation
- per-session durable model/selection events (dsh model-selection projection: lastUsed/pending)
- plugin manager/market UI + dynamic vm plugins (dsh survey 2026-12-09 — see skill lessons)

## Credits & license

All first-party code in this repo is ours — released under the
**MIT License** (see [LICENSE](LICENSE)).

Bundled third-party content: [`vendor/claude-bughunter/`](vendor/claude-bughunter/)
— Claude BugHunter, (CC BY 4.0) © Sachin Sharma. Attribution and license
terms are preserved in [`NOTICE-claude-bughunter.md`](NOTICE-claude-bughunter.md);
the 85 bundled bug-hunt skills derive from it (descriptions shortened for the
prompt catalog, originals kept in `description_full`; authorized-targets-only).
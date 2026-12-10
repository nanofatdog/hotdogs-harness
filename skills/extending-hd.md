---
name: extending-hd
description: How to extend hotdogs-harness — write plugins, tools, skills, and config. Load this before modifying hh itself.
---

# Extending hotdogs-harness

## Layout
- `hotdogs_harness/` — the Python package (core + plugins + web UI)
- `config.toml` — provider, agent, web, plugins, limits
- `skills/` — markdown skills (frontmatter: name, description)
- `memory/MEMORY.md` + `memory/USER.md` — persistent memory (agent notes / user profile), injected into every prompt; edited via the `memory` tool (atomic add/patch/remove ops, char budget)
- `sessions/<id>/log.jsonl` — append-only session logs (source of truth)

## Architecture (everything is a plugin)
A running hh is a `Context` that plugins mount onto:
- `ctx.tools` — tool registry: `Tool(name, description, parameters, func, readonly)`
- `ctx.prompt_sections` — callables appending system-prompt sections
- `ctx.register_service(name, obj)` / `ctx.service(name)` — shared services
- `ctx.on(event, fn)` / `ctx.emit(event, ...)` — event bus (`session/event`,
  `tools/pre-execute`, `tools/post-execute`, `plugin/loaded`)
- `ctx.llm()` — the model adapter (plugin `llm_openai`; any OpenAI-compatible server)
- `ctx.store` — session store (create/open/list, broadcast, cancel, offload)

## Write a plugin
Create `hotdogs_harness/plugins/myplugin.py`, or an out-of-tree
`<home>/plugins/myplugin.py` (loaded automatically):

```python
from hotdogs_harness.tools import Tool

def setup(ctx):
    def hello(ctx_, name="world", **kw):
        return f"hello {name}"

    ctx.tools.register(Tool(
        name="hello",
        description="Say hello",
        parameters={"type": "object",
                    "properties": {"name": {"type": "string"}}},
        func=hello, readonly=True,
    ))
```

Then add `"myplugin"` to `[plugins] enabled` in config.toml.

Rules:
- Tool func signature: `func(ctx, **kwargs) -> str`.
- Return honest errors (`"ERROR: ..."`) instead of raising — the model
  self-corrects from the message.
- Mark read-only tools `readonly=True`; the loop runs them in parallel.
- Keep outputs small; huge results are truncated + offloaded automatically.

## Session events (log is the source of truth)
Durable types: `session/created`, `user/message`, `assistant/message`,
`tool/call`, `tool/result`, `turn/start`, `turn/end`, `turn/error`.
Live frames (broadcast, not persisted): `assistant/chunk`, `step/start`.
Model history is projected from the log (`Session.project_messages`), so
what the model sees is always reconstructable.

## Agent loop facts
- turn → step* → turn/end; `max_steps` is the iteration budget
- read-only tool calls run in parallel (ThreadPoolExecutor, max 4)
- cancellation: `ctx.store.cancel(sid)` — checked between steps
- oversized tool output → truncated + saved under `sessions/<id>/outputs/`

## Skills
Drop a markdown file into `skills/` with frontmatter `name` + `description`;
it appears in the system prompt index; the agent loads the full text with
`view_skill`.
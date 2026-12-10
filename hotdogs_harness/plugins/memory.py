"""Memory plugin — persistent memory (v0.7.3).

Two stores, both injected into EVERY system prompt:
  - memory/MEMORY.md — the agent's own notes (environment, conventions, lessons)
  - memory/USER.md   — the user profile (who the user is, preferences, corrections)

The agent edits them through ONE `memory` tool with atomic operations
(add / patch / remove) checked against a per-store character budget; when a
batch would exceed the budget it is rejected with the current content shown,
so the agent removes or shortens stale entries instead of silently losing
data. Manual editing happens in the Web UI Memory modal (two textareas).

Entries are bullet lines ("- fact") — declarative facts, not instructions.
Reusable procedures belong in a skill, not in memory.
"""

from ..tools import Tool

DEFAULT_BUDGET = 2000


class MemoryService:
    def __init__(self, ctx):
        self.ctx = ctx
        self.dir = ctx.home / "memory"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.paths = {"memory": self.dir / "MEMORY.md",
                      "user": self.dir / "USER.md"}
        self.budget = int(ctx.config.get("memory", "budget_chars", DEFAULT_BUDGET) or DEFAULT_BUDGET)
        self._migrate()
        for target, path in self.paths.items():
            if not path.exists():
                title = "Memory" if target == "memory" else "User Profile"
                path.write_text(f"# {title}\n", encoding="utf-8")

    def _migrate(self):
        """v0.7.2 single-file memory.md -> MEMORY.md (original kept as .bak)."""
        old = self.dir / "memory.md"
        if old.exists() and not self.paths["memory"].exists():
            body = old.read_text(encoding="utf-8", errors="replace")
            lines = [l for l in body.splitlines() if l.strip() != "# Memory"]
            self.paths["memory"].write_text("# Memory\n" + "\n".join(lines) + "\n", encoding="utf-8")
            old.rename(self.dir / "memory.md.bak")

    def read(self, target="memory"):
        return self.paths[target].read_text(encoding="utf-8", errors="replace")

    def write(self, target, text):
        """Manual/UI write (whole-store replace), budget-checked."""
        if target not in self.paths:
            return "ERROR: target must be 'memory' or 'user'"
        text = str(text)
        if len(text) > self.budget:
            return (f"ERROR: {target} store would be {len(text)} chars — over the "
                    f"{self.budget}-char budget. Remove or shorten entries first.")
        self.paths[target].write_text(text, encoding="utf-8")
        return f"{target} memory saved ({len(text)}/{self.budget} chars)"

    def operate(self, target, operations):
        """Atomic batch: ALL operations apply or NONE do."""
        if target not in self.paths:
            return "ERROR: target must be 'memory' or 'user'"
        if not isinstance(operations, list) or not operations:
            return "ERROR: operations must be a non-empty list"
        cur = self.read(target)
        text = cur
        for i, op in enumerate(operations):
            if not isinstance(op, dict):
                return f"ERROR: op {i}: must be an object"
            action = str(op.get("action", "")).lower()
            content = op.get("content")
            old_text = op.get("old_text")
            if action == "add":
                if not content or not str(content).strip():
                    return f"ERROR: op {i}: add requires non-empty content"
                one = " ".join(str(content).split())  # one entry = one line
                text = text.rstrip("\n") + "\n- " + one + "\n"
            elif action == "patch":
                if not old_text or content is None:
                    return f"ERROR: op {i}: patch requires old_text and content"
                n = text.count(old_text)
                if n != 1:
                    return (f"ERROR: op {i}: old_text must occur exactly once in {target} "
                            f"(found {n}) — the whole batch is unchanged")
                text = text.replace(old_text, str(content))
            elif action == "remove":
                if not old_text:
                    return f"ERROR: op {i}: remove requires old_text"
                lines = text.splitlines()
                hits = sum(1 for l in lines if old_text in l)
                if hits != 1:
                    return (f"ERROR: op {i}: old_text must match exactly one entry line "
                            f"(found {hits}) — the whole batch is unchanged")
                text = "\n".join(l for l in lines if old_text not in l) + "\n"
            else:
                return f"ERROR: op {i}: action must be add, patch or remove"
        if len(text) > self.budget:
            return (f"ERROR: batch would make {target} {len(text)} chars — over the "
                    f"{self.budget}-char budget. Remove or shorten stale entries "
                    f"(in this same batch) and retry. Current content:\n" + cur)
        self.paths[target].write_text(text, encoding="utf-8")
        return f"memory ok: {target} now {len(text)}/{self.budget} chars ({len(operations)} op/s applied)"

    def render(self, ctx):
        mem = self.read("memory").strip()
        usr = self.read("user").strip()
        return "\n".join([
            f"## Memory (persistent notes across sessions — budget {self.budget} chars/store, edit with the `memory` tool)",
            mem or "(empty)",
            "",
            f"## User profile (who the user is — budget {self.budget} chars, edit with the `memory` tool)",
            usr or "(empty)",
        ])


MEMORY_DESC = (
    "Persistent memory that survives across sessions — injected into EVERY system prompt. "
    "Two stores: target 'memory' = your notes (environment facts, conventions, lessons learned); "
    "target 'user' = who the user is (name, role, preferences, corrections, style). "
    "operations = an ATOMIC batch [{action, content?, old_text?}]: ALL operations apply or NONE do. "
    "add: content becomes a new '- ' bullet entry (keep it one line). "
    "patch: old_text (must occur exactly once) is replaced by content, keeping the rest of the "
    "entry — use it to correct or shorten a stale fact. "
    "remove: deletes the single entry line containing old_text. "
    "BUDGET: each store is capped in chars; an over-budget batch is rejected with the current "
    "content shown — remove or shorten stale entries in the same batch instead of skipping the "
    "save. Write declarative facts, not instructions ('User prefers concise responses', NOT "
    "'Always respond concisely'). Skip trivial/obvious or easily re-discovered info; reusable "
    "procedures and workflows belong in a SKILL, not memory."
)


def setup(ctx):
    svc = MemoryService(ctx)
    ctx.register_service("memory", svc)
    ctx.prompt_sections.append(svc.render)

    def _memory(ctx_, target="memory", operations=None, **kw):
        return svc.operate(target, operations or [])

    ctx.tools.register(Tool(
        name="memory",
        description=MEMORY_DESC,
        parameters={"type": "object", "properties": {
            "target": {"type": "string", "enum": ["memory", "user"],
                       "description": "Which store: 'memory' (your notes) or 'user' (user profile). Default 'memory'."},
            "operations": {"type": "array",
                           "items": {"type": "object", "properties": {
                               "action": {"type": "string", "enum": ["add", "patch", "remove"]},
                               "content": {"type": "string",
                                           "description": "New entry text (add) or replacement text (patch)."},
                               "old_text": {"type": "string",
                                            "description": "Exact span to replace (patch) or the entry line to delete (remove) — must occur exactly once."},
                           }, "required": ["action"]},
                           "description": "Atomic batch of operations applied to the chosen store."},
        }, "required": ["operations"]},
        func=_memory, plugin="memory",
    ))
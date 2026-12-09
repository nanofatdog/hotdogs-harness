"""Modes plugin: operating modes (dsh-style profile/mode idea).

- standard: everything enabled (default)
- minimal:  core tools only (files, shell, skills, memory)
- creative: everything + higher temperature

Re-applies live when settings are updated (ctx 'settings/updated' event).
"""

CORE_TOOLS = {
    "read_file", "write_file", "patch_file", "list_dir", "search_files",
    "terminal", "list_skills", "view_skill", "memory_read", "memory_add",
    "todo_write", "list_subagents",
}


def setup(ctx):
    def apply():
        mode = str(ctx.config.get("agent", "mode", "standard")).lower()
        ctx.tools.filter = None
        llm = ctx.service("llm")
        base_t = float(ctx.config.get("agent", "temperature", 0.6))
        if llm is not None:
            llm.temperature = base_t
        if mode == "minimal":
            ctx.tools.filter = set(CORE_TOOLS)
            ctx.log(f"mode=minimal — core tools only ({len(CORE_TOOLS)} allowed)")
        elif mode == "creative":
            if llm is not None:
                llm.temperature = max(base_t, 0.9)
            ctx.log("mode=creative — temperature raised")
        elif mode != "standard":
            ctx.log(f"mode '{mode}' unknown — falling back to standard")
        return mode

    applied = apply()
    ctx.on("settings/updated", lambda _p: apply())
    ctx.emit("mode/applied", mode=applied)
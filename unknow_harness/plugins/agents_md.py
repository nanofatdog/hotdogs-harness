"""AGENTS.md plugin: standing instruction chain (dsh-style).

Loads, in order, and injects as one prompt section:
  1. <project>/AGENTS.md — project root = nearest ancestor with .git,
     else the working directory (dsh project-root rule)
  2. <home>/AGENTS.md    — harness-global instructions

Each file is budgeted (agent.instructions_max_chars, default 12000) and a
truncation notice tells the model to read the file directly for the rest.
"""
from pathlib import Path


def _project_root(workdir):
    p = Path(workdir)
    while True:
        if (p / ".git").exists():
            return p
        if p.parent == p:
            return Path(workdir)
        p = p.parent


def setup(ctx):
    state = {"logged": False}

    def render(ctx_):
        budget = int(ctx_.config.get("agent", "instructions_max_chars", 12000))
        candidates = [
            ("project", _project_root(ctx_.cwd()) / "AGENTS.md"),
            ("harness", ctx_.home / "AGENTS.md"),
        ]
        parts, loaded = [], []
        seen = set()
        for kind, path in candidates:
            try:
                if not path.is_file():
                    continue
                rp = str(path.resolve())
                if rp in seen:  # project root == harness home: keep the first
                    continue
                seen.add(rp)
                text = path.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if not text:
                continue
            if len(text) > budget:
                text = (text[:budget] +
                        f"\n\n[truncated at {budget} chars — read {path} "
                        f"directly for the rest]")
            parts.append(f"### Source: {kind} — {path}\n{text}")
            loaded.append(str(path))
        if not parts:
            return ""
        if not state["logged"]:
            ctx_.log(f"AGENTS.md chain: {', '.join(loaded)}")
            state["logged"] = True
        return ("## Agent instructions (AGENTS.md)\n"
                "Standing instructions for this project/harness. Follow them:\n\n"
                + "\n\n".join(parts))

    ctx.prompt_sections.append(render)
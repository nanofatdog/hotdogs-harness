"""Skills plugin (dsh-aligned): ranked discovery, invocation policy, catalog.

Discovery roots by rank (lower rank wins duplicate names), dsh-style:
  100  <project>/.agents/skills   (project-agents)
  150  <project>/skills           (project)
  300  custom dirs                (skills.custom_dirs in config.toml)
  400  <home>/skills              (user)
Project root = nearest ancestor containing .git, else the workdir.

Skill identity: kebab-case name ([a-z0-9]+(-[a-z0-9]+)*). Bundles are
<name>/SKILL.md (+ optional scripts/references); flat <name>.md also works.

Frontmatter: name, description, when_to_use, disable-model-invocation,
user-invocable. The prompt catalog lists only model-invocable skills, by
name + description (dsh keeps "when to use" for the tool output, not the
catalog — keeps the prompt small).

Agent-learned skills (skill_manage, self-improvement) are
written to <project>/.agents/skills/<name>/ — the highest-rank root, so
learned skills override bundled ones by name; bundled/vendor skills are
never modified or deleted by the tool.
"""
from pathlib import Path
import shutil

from ..tools import Tool

NAME_RE = __import__("re").compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TRUTHY = ("true", "1", "yes", "on")


def _parse_frontmatter(text):
    """Return (meta, body). Supports `key: value` lines; quoted values."""
    meta, body = {}, text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            block = text[3:end]
            body = text[end + 4:]
            for line in block.splitlines():
                line = line.strip()
                if not line or line.startswith("#") or ":" not in line:
                    continue
                k, _, v = line.partition(":")
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                meta[k.strip()] = v
    return meta, body


class SkillsService:
    def __init__(self, ctx):
        self.ctx = ctx
        self.index = {}
        self.reload()

    def _project_root(self):
        p = Path(self.ctx.cwd())
        while True:
            if (p / ".git").exists():
                return p
            if p.parent == p:
                return Path(self.ctx.cwd())
            p = p.parent

    def _roots(self):
        root = self._project_root()
        roots = [
            (100, root / ".agents" / "skills", "project-agents"),
            (150, root / "skills", "project"),
            (400, self.ctx.home / "skills", "user"),
        ]
        custom = self.ctx.config.get("skills", "custom_dirs", []) or []
        for d in custom:
            roots.append((300, Path(str(d)).expanduser(), "custom"))
        return sorted(roots, key=lambda r: r[0])

    def reload(self):
        self.index = {}
        for rank, d, source in self._roots():
            if not d.is_dir():
                continue
            try:
                entries = sorted(d.iterdir())
            except OSError:
                continue
            for entry in entries:
                if entry.is_dir():
                    f = entry / "SKILL.md"
                    if not f.is_file():
                        continue
                    default_name = entry.name
                elif entry.suffix == ".md":
                    f = entry
                    default_name = entry.stem
                else:
                    continue
                try:
                    meta, _ = _parse_frontmatter(
                        f.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
                name = (meta.get("name") or default_name).strip()
                if not NAME_RE.match(name):
                    self.ctx.log(
                        f"skill '{name}' skipped: name must be kebab-case "
                        f"(lowercase letters/digits/hyphens)")
                    continue
                if name in self.index:  # a lower-rank root already provided it
                    continue
                model_invocable = (
                    str(meta.get("disable-model-invocation", "")).lower()
                    not in TRUTHY)
                user_invocable = (
                    str(meta.get("user-invocable", "true")).lower()
                    in TRUTHY)
                self.index[name] = {
                    "name": name,
                    "description": meta.get("description", "").strip(),
                    "when_to_use": meta.get("when_to_use", "").strip(),
                    "path": str(f),
                    "source": source,
                    "rank": rank,
                    "model_invocable": model_invocable,
                    "user_invocable": user_invocable,
                }


def setup(ctx):
    svc = SkillsService(ctx)
    ctx.register_service("skills", svc)

    def render(ctx_):
        visible = [s for s in svc.index.values() if s["model_invocable"]]
        if not visible:
            return ""
        lines = ["## Skills",
                 "Reusable procedures. Before doing a kind of task, load the "
                 "matching skill with view_skill:"]
        for s in sorted(visible, key=lambda x: x["name"]):
            desc = s["description"]
            lines.append(f"- {s['name']}: {desc}" if desc else f"- {s['name']}")
        return "\n".join(lines)

    ctx.prompt_sections.append(render)

    def render_learning(ctx_):
        return (
            "## Learning & memory\\n"
            "- memory tool: durable FACTS that apply to every session (environment, "
            "conventions, user preferences). Declarative, small, high-signal; the "
            "store is budgeted — replace or shorten stale entries instead of appending.\\n"
            "- skill_manage: durable PROCEDURES (workflows, command/API recipes, "
            "pitfalls, corrections for a kind of task). After hard or iterative work, "
            "or when the user corrects your approach, save the lesson as a skill: "
            "imperative rule + why — no play-by-play logs. Check list_skills first; "
            "patch an existing skill instead of creating a near-duplicate.\\n"
            "- session_search: recall what happened in past conversations.\\n"
            "- Never store secrets, credentials, keys, or personal network details "
            "in memory or skills.")

    ctx.prompt_sections.append(render_learning)

    def _list_skills(ctx_, **kw):
        if not svc.index:
            return "(no skills installed)"
        lines = []
        for n in sorted(svc.index):
            s = svc.index[n]
            line = f"{n}: {s['description']}  [source: {s['source']}]"
            if s["when_to_use"]:
                line += f" — when: {s['when_to_use']}"
            flags = []
            if not s["model_invocable"]:
                flags.append("model-disabled")
            if not s["user_invocable"]:
                flags.append("user-disabled")
            if flags:
                line += f" ({', '.join(flags)})"
            lines.append(line)
        return "\n".join(lines)

    def _view_skill(ctx_, name, **kw):
        svc.reload()  # skills change often; always read fresh
        key = str(name).strip()
        s = svc.index.get(key)
        if not s:
            avail = ", ".join(sorted(svc.index)) or "(none)"
            return f"ERROR: skill '{name}' not found. Available: {avail}"
        if not s["model_invocable"]:
            return (f"ERROR: skill '{key}' is marked "
                    f"disable-model-invocation — not loadable by the model")
        try:
            text = Path(s["path"]).read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            return f"ERROR: cannot read skill: {e}"
        out = [f'<skill_content name="{key}">', text.strip(),
               "</skill_content>"]
        p = Path(s["path"])
        if p.name == "SKILL.md":
            out.append(f'<skill_resources dir="{p.parent}">relative '
                       f'scripts/references resolve from this directory</'
                       f'skill_resources>')
        return "\n".join(out)

    ctx.tools.register(Tool(
        name="list_skills",
        description="List available skills with source, when-to-use and "
                    "invocation flags.",
        parameters={"type": "object", "properties": {}},
        func=_list_skills, readonly=True, plugin="skills",
    ))
    ctx.tools.register(Tool(
        name="view_skill",
        description="Load a skill's full instructions by name.",
        parameters={"type": "object", "properties": {
            "name": {"type": "string", "description": "skill name"},
        }, "required": ["name"]},
        func=_view_skill, readonly=True, plugin="skills",
    ))

    # -- skill_manage: agent-written procedural memory -----------------------
    learn_root = svc._project_root() / ".agents" / "skills"

    def _skill_md(name, category=None):
        """Validate + resolve the SKILL.md path inside the learned-skills root."""
        name = str(name or "").strip()
        if not NAME_RE.match(name) or len(name) > 64:
            return None
        base = learn_root
        if category:
            cat = str(category).strip()
            if not cat or not all(c.isalnum() or c in "-_" for c in cat):
                return None
            base = base / cat
        return base / name / "SKILL.md"

    def _skill_manage(ctx_, action="create", name="", category=None, content=None,
                      description=None, old_string=None, new_string=None,
                      file_path=None, file_content=None, **kw):
        action = str(action or "").strip().lower()
        name = str(name or "").strip()
        f = _skill_md(name, category)
        if f is None and action != "delete":
            return (f"ERROR: invalid skill name '{name}' — kebab-case "
                    f"(lowercase letters/digits/hyphens), max 64 chars")
        if action == "delete":
            if f is None:
                return f"ERROR: invalid skill name '{name}'"
            d = f.parent
            try:
                within = str(d.resolve()).startswith(str(learn_root.resolve()))
            except OSError:
                within = False
            if not within or not d.is_dir():
                return (f"ERROR: learned skill '{name}' not found under "
                        f"{learn_root} — bundled/vendor skills cannot be deleted")
            shutil.rmtree(d)
            svc.reload()
            return f"deleted skill '{name}' ({d})"
        if action == "create":
            if f.exists():
                return (f"ERROR: skill '{name}' already exists at {f} — "
                        f"use action=patch to update it")
            desc = str(description or "").strip()
            body = str(content or "").strip()
            if not body:
                return "ERROR: create requires content (the full SKILL.md text)"
            if body.startswith("---"):
                meta, _ = _parse_frontmatter(body)
                fm_name = (meta.get("name") or "").strip()
                if fm_name and fm_name != name:
                    return f"ERROR: frontmatter name '{fm_name}' != skill name '{name}'"
                desc = (meta.get("description") or desc).strip()
            else:
                if not desc:
                    return ("ERROR: create needs a description (in frontmatter or "
                            "the description parameter)")
                body = f"---\\nname: {name}\\ndescription: {desc}\\n---\\n\\n{body}\\n"
            if not desc:
                return "ERROR: skill needs a description"
            if len(desc) > 60:
                return (f"ERROR: description is {len(desc)} chars (max 60) — "
                        "format: 'Use when <trigger>. <behavior>.'")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(body if body.endswith("\\n") else body + "\\n",
                         encoding="utf-8")
            svc.reload()
            return f"created skill '{name}' at {f} (catalog refreshed)"
        if action == "patch":
            if not f.exists():
                return f"ERROR: skill '{name}' not found at {f} — create it first"
            text = f.read_text(encoding="utf-8", errors="replace")
            old = str(old_string or "")
            new = str(new_string if new_string is not None else "")
            if not old:
                return "ERROR: patch requires old_string"
            n = text.count(old)
            if n == 0:
                return f"ERROR: old_string not found in SKILL.md of '{name}'"
            if n > 1:
                return (f"ERROR: old_string matches {n} places — make it unique "
                        f"(add surrounding context)")
            f.write_text(text.replace(old, new, 1), encoding="utf-8")
            svc.reload()
            return f"patched skill '{name}'"
        if action in ("write_file", "remove_file"):
            p = Path(str(file_path or ""))
            if not str(file_path or "").strip() or p.is_absolute() or ".." in p.parts:
                return ("ERROR: file_path must be relative to the skill directory "
                        "(e.g. references/api.md or scripts/check.sh)")
            sdir = f.parent
            if not sdir.is_dir():
                return f"ERROR: skill '{name}' not found — create it first"
            target = sdir / p
            try:
                if not str(target.resolve()).startswith(str(sdir.resolve())):
                    raise ValueError
            except ValueError:
                return "ERROR: file_path escapes the skill directory"
            if action == "write_file":
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(str(file_content or ""), encoding="utf-8")
                return f"wrote {p} for skill '{name}'"
            if not target.is_file():
                return f"ERROR: {p} not found for skill '{name}'"
            target.unlink()
            return f"removed {p} from skill '{name}'"
        return (f"ERROR: unknown action '{action}' — "
                "create | patch | write_file | remove_file | delete")

    ctx.tools.register(Tool(
        name="skill_manage",
        description=("Create, update, or delete skills — your procedural memory for "
                     "recurring tasks. Actions: create (name + content + description), "
                     "patch (name + old_string + new_string — targeted fix, preferred), "
                     "write_file/remove_file (supporting files under the skill dir), "
                     "delete (remove a learned skill). Skills live in "
                     "<project>/.agents/skills/<name>/SKILL.md; write lessons, not logs: "
                     "imperative rule + why. Check list_skills first and patch an existing "
                     "skill instead of duplicating. Description max 60 chars: "
                     "'Use when <trigger>. <behavior>.'"),
        parameters={"type": "object", "properties": {
            "action": {"type": "string",
                       "enum": ["create", "patch", "write_file", "remove_file", "delete"]},
            "name": {"type": "string", "description": "skill name (kebab-case, max 64 chars)"},
            "category": {"type": "string",
                         "description": "optional category subdirectory (e.g. 'devops')"},
            "content": {"type": "string",
                        "description": "full SKILL.md text for create (frontmatter optional)"},
            "description": {"type": "string",
                            "description": "short description, max 60 chars"},
            "old_string": {"type": "string", "description": "text to find (patch)"},
            "new_string": {"type": "string", "description": "replacement (patch)"},
            "file_path": {"type": "string",
                          "description": "supporting file path relative to the skill dir"},
            "file_content": {"type": "string", "description": "content for write_file"},
        }, "required": ["action", "name"]},
        func=_skill_manage, readonly=False, plugin="skills",
    ))
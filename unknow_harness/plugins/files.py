"""File tools: read_file, write_file, patch_file, list_dir, search_files."""
import os
import re
from pathlib import Path

from ..tools import Tool

BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".mp3", ".mp4",
    ".wav", ".zip", ".gz", ".xz", ".bz2", ".7z", ".rar", ".so", ".bin",
    ".exe", ".dll", ".pyc", ".db", ".sqlite", ".woff", ".woff2", ".ttf", ".otf",
}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv",
             ".cache", "dist", "build", ".hermes"}


def _resolve(ctx, path):
    p = Path(str(path)).expanduser()
    if not p.is_absolute():
        p = ctx.cwd() / p
    return p.resolve()


def _read_file(ctx, path, offset=1, limit=2000):
    p = _resolve(ctx, path)
    if not p.exists():
        return f"ERROR: file not found: {p}"
    if not p.is_file():
        return f"ERROR: not a file: {p}"
    if p.suffix.lower() in BINARY_EXTS:
        return (f"ERROR: binary file ({p.stat().st_size} bytes): {p} — "
                "inspect it with the terminal tool")
    try:
        offset = max(1, int(offset))
        limit = max(1, min(int(limit), 5000))
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception as e:
        return f"ERROR: cannot read {p}: {e}"
    total = len(lines)
    sel = lines[offset - 1: offset - 1 + limit]
    if not sel:
        return f"[{p}] {total} lines — offset {offset} is past the end"
    body = "\n".join(f"{i}|{l}" for i, l in enumerate(sel, start=offset))
    return f"[{p}] {total} lines, showing {offset}-{offset + len(sel) - 1}\n{body}"


def _write_file(ctx, path, content):
    p = _resolve(ctx, path)
    content = str(content)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    except Exception as e:
        return f"ERROR: cannot write {p}: {e}"
    return f"wrote {len(content)} chars ({content.count(chr(10)) + 1} lines) to {p}"


def _patch_file(ctx, path, old_string, new_string):
    p = _resolve(ctx, path)
    if not p.is_file():
        return f"ERROR: file not found: {p}"
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"ERROR: cannot read {p}: {e}"
    n = text.count(old_string)
    if n == 0:
        return (f"ERROR: old_string not found in {p} — "
                "read the file first and copy the exact text")
    if n > 1:
        return (f"ERROR: old_string occurs {n} times in {p} — "
                "make it unique (add surrounding context)")
    p.write_text(text.replace(old_string, new_string), encoding="utf-8")
    return f"patched {p}: replaced {len(old_string)} chars with {len(new_string)} chars"


def _list_dir(ctx, path="."):
    p = _resolve(ctx, path)
    if not p.exists():
        return f"ERROR: path not found: {p}"
    if not p.is_dir():
        return f"[file] {p} ({p.stat().st_size} bytes)"
    entries = []
    try:
        for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
            if child.name in SKIP_DIRS:
                continue
            kind = "d" if child.is_dir() else "f"
            size = "" if child.is_dir() else f" {child.stat().st_size:>10}"
            entries.append(f"{kind}{size}  {child.name}")
            if len(entries) >= 300:
                entries.append("... (truncated)")
                break
    except PermissionError as e:
        return f"ERROR: {e}"
    if not entries:
        return f"[{p}] (empty)"
    return f"[{p}]\n" + "\n".join(entries)


def _search_files(ctx, pattern, path=".", limit=50, case_insensitive=False):
    flags = re.IGNORECASE if case_insensitive else 0
    try:
        rx = re.compile(pattern, flags)
    except re.error as e:
        return f"ERROR: invalid regex: {e}"
    root = _resolve(ctx, path)
    if not root.exists():
        return f"ERROR: path not found: {root}"
    candidates = [root] if root.is_file() else []
    if not root.is_file():
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                candidates.append(Path(dirpath) / fn)
    matches = []
    scanned = 0
    for fp in candidates:
        if len(matches) >= limit:
            break
        try:
            if fp.suffix.lower() in BINARY_EXTS or fp.stat().st_size > 2_000_000:
                continue
            with open(fp, encoding="utf-8", errors="replace") as f:
                for ln, line in enumerate(f, 1):
                    if rx.search(line):
                        try:
                            rel = fp.relative_to(ctx.workdir)
                        except ValueError:
                            rel = fp
                        matches.append(f"{rel}:{ln}: {line.strip()[:200]}")
                        if len(matches) >= limit:
                            break
        except OSError:
            continue
        scanned += 1
    header = f"{len(matches)} match(es) in {scanned} file(s)"
    return header + ("\n" + "\n".join(matches) if matches else "")


def setup(ctx):
    ctx.tools.register(Tool(
        name="read_file",
        description="Read a text file with line numbers; supports offset/limit pagination.",
        parameters={"type": "object", "properties": {
            "path": {"type": "string", "description": "file path (relative to workdir or absolute)"},
            "offset": {"type": "integer", "description": "first line number (default 1)"},
            "limit": {"type": "integer", "description": "max lines (default 2000)"},
        }, "required": ["path"]},
        func=_read_file, readonly=True, plugin="files",
    ))
    ctx.tools.register(Tool(
        name="write_file",
        description="Write content to a file, creating parent directories (overwrites).",
        parameters={"type": "object", "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
        }, "required": ["path", "content"]},
        func=_write_file, plugin="files",
    ))
    ctx.tools.register(Tool(
        name="patch_file",
        description="Replace an exact unique string in a file (find-and-replace).",
        parameters={"type": "object", "properties": {
            "path": {"type": "string"},
            "old_string": {"type": "string", "description": "exact text to find (must be unique)"},
            "new_string": {"type": "string"},
        }, "required": ["path", "old_string", "new_string"]},
        func=_patch_file, plugin="files",
    ))
    ctx.tools.register(Tool(
        name="list_dir",
        description="List a directory (d=dir, f=file with size).",
        parameters={"type": "object", "properties": {
            "path": {"type": "string", "description": "directory (default '.')"},
        }},
        func=_list_dir, readonly=True, plugin="files",
    ))
    ctx.tools.register(Tool(
        name="search_files",
        description="Regex search across text files; returns path:line: content matches.",
        parameters={"type": "object", "properties": {
            "pattern": {"type": "string", "description": "regex"},
            "path": {"type": "string", "description": "root dir or file (default '.')"},
            "limit": {"type": "integer", "description": "max matches (default 50)"},
            "case_insensitive": {"type": "boolean"},
        }, "required": ["pattern"]},
        func=_search_files, readonly=True, plugin="files",
    ))
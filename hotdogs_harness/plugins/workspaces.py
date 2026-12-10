"""Workspaces plugin (dsh parity): workspace-folder management.

A workspace = a registered folder with a stable uuid id, canonical realpath
and display title. Sessions bind to a workspace through their cwd: the UI
groups sessions per workspace ("which session lives in which folder"), and
the agent's file tools (terminal, read/write/search, skills discovery,
AGENTS.md) resolve against the current session's cwd.

Registry: <home>/workspaces.json (atomic tmp+rename writes, thread lock).
`delete` unregisters only — it never deletes the folder or its sessions
(dsh semantics). The configured agent workdir is auto-registered as the
default workspace on first load.
"""
import json
import os
import threading
import time
import uuid
from pathlib import Path

from ..tools import Tool


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _rp(path):
    try:
        return str(Path(str(path)).expanduser().resolve())
    except OSError:
        return str(Path(str(path)).expanduser())


class WorkspaceService:
    def __init__(self, ctx):
        self.ctx = ctx
        self.file = Path(ctx.home) / "workspaces.json"
        self._lock = threading.Lock()
        self.items = {}
        self._load()
        self._ensure_default()

    # -- persistence ---------------------------------------------------------
    def _load(self):
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("workspaces"), dict):
                self.items = {str(k): v for k, v in data["workspaces"].items()}
        except (OSError, ValueError):
            self.items = {}

    def _save(self):
        try:
            tmp = self.file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps({"workspaces": self.items},
                                      ensure_ascii=False, indent=1),
                           encoding="utf-8")
            os.replace(tmp, self.file)
        except OSError as e:
            self.ctx.log(f"workspaces: save failed: {e}")

    def _add_locked(self, path, title=None):
        wd = _rp(self.ctx.workdir)
        rec = {"id": uuid.uuid4().hex[:12],
               "path": path,
               "title": (str(title).strip() if title else "") or Path(path).name or path,
               "created_at": _now(), "updated_at": _now(),
               "default": path == wd}
        self.items[rec["id"]] = rec
        return rec

    def _ensure_default(self):
        wd = _rp(self.ctx.workdir)
        with self._lock:
            for rec in self.items.values():
                if rec.get("path") == wd:
                    return
            self._add_locked(wd)
            self._save()

    # -- lookups -------------------------------------------------------------
    def get(self, wid):
        with self._lock:
            return self.items.get(str(wid))

    def by_path(self, path):
        rp = _rp(path)
        with self._lock:
            for rec in self.items.values():
                if rec.get("path") == rp:
                    return rec
        return None

    # -- mutations -----------------------------------------------------------
    def create(self, path, title=None):
        raw = str(path or "").strip()
        if not raw:
            return {"error": "path is required"}
        p = Path(raw).expanduser()
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return {"error": f"cannot create directory: {e}"}
        rp = _rp(p)
        with self._lock:
            for rec in self.items.values():
                if rec.get("path") == rp:
                    return {"workspace": rec, "created": False}
            rec = self._add_locked(rp, title)
            self._save()
            return {"workspace": rec, "created": True}

    def rename(self, wid, title):
        title = str(title or "").strip()
        if not title:
            return {"error": "title must not be empty"}
        with self._lock:
            rec = self.items.get(str(wid))
            if not rec:
                return {"error": f"unknown workspace '{wid}'"}
            if any(r["id"] != rec["id"] and r.get("title") == title
                   for r in self.items.values()):
                return {"error": f"workspace name '{title}' is already in use"}
            rec["title"] = title
            rec["updated_at"] = _now()
            self._save()
            return {"workspace": rec}

    def delete(self, wid):
        with self._lock:
            rec = self.items.pop(str(wid), None)
            if not rec:
                return {"error": f"unknown workspace '{wid}'"}
            self._save()
            return {"deleted": str(wid),
                    "note": "unregistered only — folder and sessions untouched"}

    # -- listing (with per-workspace session grouping) -----------------------
    def list(self):
        try:
            sess = self.ctx.store.list()
        except Exception:
            sess = []
        members = {}
        for s in sess:
            cwd = s.get("cwd")
            if cwd:
                members.setdefault(_rp(cwd), []).append(
                    {"id": s.get("id"), "title": s.get("title"),
                     "status": s.get("status")})
        out = []
        with self._lock:
            recs = sorted(self.items.values(),
                          key=lambda r: (not r.get("default"), r.get("created_at", "")))
            for rec in recs:
                path = rec.get("path", "")
                exists = Path(path).is_dir() if path else False
                ms = members.get(path, [])
                row = dict(rec)
                row["status"] = "ok" if exists else "missing"
                row["sessions"] = ms
                row["session_count"] = len(ms)
                out.append(row)
        return out


def setup(ctx):
    svc = WorkspaceService(ctx)
    ctx.register_service("workspaces", svc)

    def _workspaces(ctx_, action="list", path=None, title=None, workspace_id=None):
        action = str(action or "list").strip().lower()
        if action == "list":
            return json.dumps({"default_workdir": str(ctx_.workdir),
                               "workspaces": svc.list()}, ensure_ascii=False)
        if action == "create":
            r = svc.create(path, title)
            if r.get("error"):
                return f"ERROR: {r['error']}"
            w = r["workspace"]
            return (f"{'Created' if r['created'] else 'Resolved'} workspace "
                    f"{w['id']}: {w['title']} ({w['path']}) — sessions in it: "
                    f"{w.get('session_count', '?')}")
        if action == "rename":
            r = svc.rename(workspace_id, title)
            if r.get("error"):
                return f"ERROR: {r['error']}"
            return f"Renamed workspace {r['workspace']['id']} → {r['workspace']['title']}"
        if action == "delete":
            r = svc.delete(workspace_id)
            if r.get("error"):
                return f"ERROR: {r['error']}"
            return f"Unregistered workspace {r['deleted']} ({r['note']})"
        return "ERROR: action must be list, create, rename or delete"

    ctx.tools.register(Tool(
        name="workspaces",
        description=("Manage workspace folders (dsh-style): a workspace is a "
                     "registered folder sessions can live in — the session's cwd "
                     "binds it to a workspace, and file tools run against the "
                     "session cwd. Actions: list (all workspaces + which sessions "
                     "are in each), create {path, title?} (registers/creates the "
                     "folder), rename {workspace_id, title}, delete {workspace_id} "
                     "(unregister only — never deletes the folder or sessions)."),
        parameters={"type": "object", "properties": {
            "action": {"type": "string",
                       "description": "list | create | rename | delete (default list)"},
            "path": {"type": "string", "description": "folder path (create)"},
            "title": {"type": "string", "description": "display title (create/rename)"},
            "workspace_id": {"type": "string",
                             "description": "workspace id (rename/delete)"},
        }, "required": []},
        func=_workspaces, readonly=False, plugin="workspaces",
    ))
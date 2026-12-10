"""The plugin context: services, events, tools, sessions, plugins.

hd's answer to dsh's Cordis context — one shared object every plugin mounts
onto. A plugin is just a module with a setup(ctx) function.
"""
import importlib
import importlib.util
import os
import sys
import time
from pathlib import Path

from .session import SessionStore
from .tools import ToolRegistry


class Context:
    def __init__(self, config):
        self.config = config
        self.home = config.home
        wd = config.get("agent", "workdir")
        self.workdir = Path(wd).expanduser().resolve() if wd else Path(os.getcwd()).resolve()
        self.services = {}
        self.handlers = {}
        self.plugins = {}
        self.prompt_sections = []
        self.commands = {}          # dsh-style command registry (plugins/commands.py)
        self.tools = ToolRegistry(self)
        self.store = SessionStore(self)
        self.current_session_id = None
        self.current_cwd = None    # session cwd (workspace binding) — set by the agent loop
        self._quiet = False

    # -- effective cwd ------------------------------------------------------
    def cwd(self):
        """Working directory for tools: the session's cwd, else the global workdir."""
        return Path(self.current_cwd) if self.current_cwd else self.workdir

    # -- events ----------------------------------------------------------
    def on(self, event, fn):
        self.handlers.setdefault(event, []).append(fn)

    def emit(self, event, **payload):
        payload["event"] = event
        payload["ts"] = time.time()
        for fn in list(self.handlers.get(event, [])):
            try:
                fn(payload)
            except Exception as e:  # a bad handler must never break the loop
                self.log(f"event handler error ({event}): {e}")

    # -- services ----------------------------------------------------------
    def register_service(self, name, obj):
        self.services[name] = obj

    def service(self, name):
        return self.services.get(name)

    def llm(self):
        return self.services.get("llm")

    # -- plugins -----------------------------------------------------------
    def load_plugin(self, name):
        if name in self.plugins:
            return self.plugins[name]
        mod = importlib.import_module(f"hotdogs_harness.plugins.{name}")
        setup = getattr(mod, "setup", None)
        if callable(setup):
            setup(self)
        self.plugins[name] = mod
        self.emit("plugin/loaded", plugin=name)
        return mod

    def load_all(self):
        for name in self.config.plugin_list():
            try:
                self.load_plugin(name)
            except Exception as e:
                self.log(f"plugin '{name}' failed to load: {e}")
        # out-of-tree plugins: <home>/plugins/*.py, each with setup(ctx)
        otree = self.home / "plugins"
        if otree.is_dir():
            for f in sorted(otree.glob("*.py")):
                if f.stem.startswith("_"):
                    continue
                try:
                    spec = importlib.util.spec_from_file_location(f"ukh_otree_{f.stem}", f)
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[spec.name] = mod
                    spec.loader.exec_module(mod)
                    if callable(getattr(mod, "setup", None)):
                        mod.setup(self)
                    self.plugins[f.stem] = mod
                    self.emit("plugin/loaded", plugin=f.stem, source=str(f))
                except Exception as e:
                    self.log(f"out-of-tree plugin '{f.stem}' failed: {e}")

    def log(self, msg):
        if not self._quiet:
            print(f"[hd] {msg}", file=sys.stderr)
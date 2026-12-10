"""Config: config.toml + profiles + env overrides (HDH_*, legacy HH_*). Stdlib only (tomllib).

Layering (dsh-style): built-in defaults < base config.toml < profile
config.toml < env overrides. A profile is a named home under
<base>/profiles/<name>/ holding its own config.toml, sessions, skills,
memory and out-of-tree plugins — like dsh's $DSH_HOME/profiles/<name>.
"""
import copy
import json
import os
import time
import tomllib
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# dsh-style capacity defaults (verified in dsh source):
#   DEFAULT_MAX_TOKENS = 256_000  (output cap for their 1M-context models)
#   DEFAULT_CONTEXT_WINDOW = 1_000_000  (fallback when a model declares nothing)
#   contextWindow comes from the provider's /models listing.
# Ours: auto-detect the REAL context from the provider API (llama.cpp exposes
# it at /health -> max_context, no auth needed) and scale the output cap to it.
DSH_MAX_TOKENS_CAP = 256_000
DSH_DEFAULT_CONTEXT_WINDOW = 1_000_000
_AUTO_CTX_CACHE = {}
_AUTO_CTX_TTL = 3600.0


def auto_context_window(base_url, timeout=4):
    """Real context window from the provider API. llama.cpp /health returns
    {"max_context": N, ...} without auth; cached per base_url for 1h.
    Returns 0 when the provider does not report one."""
    base = (base_url or "").rstrip("/")
    if not base:
        return 0
    now = time.time()
    hit = _AUTO_CTX_CACHE.get(base)
    if hit and now - hit[1] < _AUTO_CTX_TTL:
        return hit[0]
    ctx = 0
    origin = base[:-3] if base.endswith("/v1") else base
    try:
        req = urllib.request.Request(origin + "/health",
                                     headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
        mc = int(data.get("max_context") or 0)
        if mc > 0:
            ctx = mc
    except Exception:
        ctx = 0
    _AUTO_CTX_CACHE[base] = (ctx, now)
    return ctx

DEFAULTS = {
    "provider": {
        "base_url": "http://localhost:8080/v1",   # any OpenAI-compatible server; override in config.toml / HDH_BASE_URL
        "api_key": "",                            # set your key (config.toml / HDH_API_KEY)
        "model": "",                              # model id (config.toml / HDH_MODEL)
    },
    "agent": {
        "max_steps": 40,
        "temperature": 0.6,
        "mode": "standard",        # standard | minimal | creative
        "think_level": "auto",     # auto | low | medium | high (reasoning_effort)
        "context_window": 0,       # 0 = auto; token-based compaction trigger + context meter
        "max_tokens": 0,           # 0 = provider default; sent as max_tokens when > 0
        "workdir": None,           # None = the directory hh was launched from
        "language": "",            # "" = auto (match user) | English | Thai | Chinese (strict, no mixing)
        "instructions_max_chars": 12000,  # AGENTS.md per-file budget
        "ask_timeout": 1800,        # ask_user_question wait (s); 0 = wait forever
    },
    "subagents": {"max_parallel": 4, "max_depth": 2},
    "skills": {"custom_dirs": []},
    "approvals": {"policy": "auto", "timeout": 300},
    "compaction": {"max_events": 120, "keep_user_turns": 6,
                   "threshold_percent": 0},  # 0 = auto: 0.50 if cw≥512K else 0.75
    "models": [],  # registry: [{id, name?, base_url?, api_key?}] (dsh-style catalog additions)
    "web": {"host": "127.0.0.1", "port": 3090},
    "plugins": {
        "enabled": [
            "llm_openai", "files", "shell", "webtools",
            "skills", "memory", "delegate", "subagent",
            "agents_md", "todo", "commands", "modes", "webui",
            "askuser",
        ],
    },
    "limits": {"max_tool_output": 20000, "max_history_units": 90},
}

ENV_OVERRIDES = {
    ("provider", "base_url"): "HDH_BASE_URL",
    ("provider", "api_key"): "HDH_API_KEY",
    ("provider", "model"): "HDH_MODEL",
    ("web", "port"): "HDH_PORT",
    ("agent", "workdir"): "HDH_WORKDIR",
}
# legacy HH_* env names still work (HDH_* wins when both set)
ENV_FALLBACKS = {v: "HH_" + v[4:] for v in ENV_OVERRIDES.values()}


def deep_merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        else:
            base[k] = v


class Config:
    def __init__(self, data, home, base_home=None, profile=None):
        self.data = data
        self.home = Path(home)
        self.base_home = Path(base_home or home)
        self.profile = profile

    def get(self, section, key, default=None):
        return self.data.get(section, {}).get(key, default)

    def set(self, section, key, value):
        self.data.setdefault(section, {})[key] = value

    def plugin_list(self):
        return list(self.get("plugins", "enabled", []) or [])

    def get_top(self, key, default=None):
        """Top-level value (not a section/key pair) — e.g. the models registry list."""
        return self.data.get(key, default)

    def set_top(self, key, value):
        self.data[key] = value

    def model_capacity(self):
        """(context_window, max_tokens) for the current provider model: a
        registry entry (id match; base_url must match when set) wins, agent.*
        globals are the fallback. 0 = unset -> dsh-style auto-resolution:
        context_window is fetched from the provider (/health max_context,
        cached 1h) and max_tokens defaults to min(256k, max(4096, ctx//4)) —
        dsh caps output at 256k for its 1M-context models; we scale the cap
        to the real local context. Explicit values always win."""
        cw = int(self.get("agent", "context_window", 0) or 0)
        mt = int(self.get("agent", "max_tokens", 0) or 0)
        model = self.get("provider", "model", "")
        base = (self.get("provider", "base_url", "") or "").rstrip("/")
        for e in (self.get_top("models") or []):
            if not isinstance(e, dict) or e.get("id") != model:
                continue
            ebase = (e.get("base_url") or "").rstrip("/")
            if ebase and ebase != base:
                continue
            try:
                if e.get("context_window"):
                    cw = int(e["context_window"])
                if e.get("max_tokens"):
                    mt = int(e["max_tokens"])
            except (TypeError, ValueError):
                pass
            break
        if cw <= 0:
            cw = auto_context_window(base)
        if mt <= 0 and cw > 0:
            mt = min(DSH_MAX_TOKENS_CAP, max(4096, cw // 4))
        return cw, mt


def load_config(home=None, profile=None):
    base_home = Path(home or os.environ.get("HDH_HOME") or os.environ.get("HH_HOME") or REPO_ROOT).expanduser().resolve()
    home = (base_home / "profiles" / profile) if profile else base_home
    data = copy.deepcopy(DEFAULTS)
    # shared base layer
    base_cf = base_home / "config.toml"
    if base_cf.exists():
        with open(base_cf, "rb") as f:
            deep_merge(data, tomllib.load(f))
    # profile overlay
    if profile:
        prof_cf = home / "config.toml"
        if prof_cf.exists():
            with open(prof_cf, "rb") as f:
                deep_merge(data, tomllib.load(f))
    cfg = Config(data, home, base_home=base_home, profile=profile)
    for (section, key), env in ENV_OVERRIDES.items():
        val = os.environ.get(env) or os.environ.get(ENV_FALLBACKS.get(env, ""))
        if val is not None:
            cfg.set(section, key, int(val) if key == "port" else val)
    return cfg


# -- TOML output (config dump + settings save) -------------------------------
def toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if v is None:
        return '""'
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def dump_toml(data):
    lines = []

    def is_table_array(v):
        return isinstance(v, list) and v and all(isinstance(x, dict) for x in v)

    def emit(d, prefix=""):
        for k, v in d.items():
            if isinstance(v, dict) or is_table_array(v):
                continue
            lines.append(f"{k} = {toml_value(v)}")
        for k, v in d.items():
            if isinstance(v, dict):
                lines.append(f"\n[{prefix}{k}]")
                emit(v, prefix + k + ".")
            elif is_table_array(v):
                for entry in v:
                    lines.append(f"\n[[{prefix}{k}]]")
                    emit(entry, prefix + k + ".")

    emit(data)
    return "\n".join(lines) + "\n"


def save_config(cfg, path=None):
    path = Path(path or cfg.home / "config.toml")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_toml(cfg.data), encoding="utf-8")
    return str(path)
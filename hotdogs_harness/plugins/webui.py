"""Web UI surface: stdlib HTTP server + SSE streaming chat window.

A dsh-style 'web window' in our own minimal form: one server, one page,
server-sent events for live agent output, JSON APIs for sessions/skills/memory.
"""
import json
import mimetypes
import queue
import re
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from .. import __version__
from ..agent import Agent
from ..config import REPO_ROOT
from ..session import DURABLE

STATIC = Path(__file__).resolve().parent.parent / "web" / "static"

# -- file serving / upload constants (dsh-style attachment support) ----------
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico"}
TEXT_EXT = {".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".json",
            ".toml", ".yaml", ".yml", ".html", ".css", ".sh", ".c", ".cpp",
            ".h", ".java", ".rs", ".go", ".rb", ".php", ".csv", ".log",
            ".ini", ".cfg", ".xml", ".sql", ".lua", ".ini"}
MAX_SERVE = 50 * 1024 * 1024      # 50 MB served per file request (video clips)
MEDIA_MIME = {".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
              ".m4v": "video/x-m4v", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo",
              ".ogv": "video/ogg", ".mp3": "audio/mpeg", ".wav": "audio/wav",
              ".ogg": "audio/ogg", ".oga": "audio/ogg", ".m4a": "audio/mp4",
              ".flac": "audio/flac", ".aac": "audio/aac"}
MAX_UPLOAD = 20 * 1024 * 1024     # 20 MB per uploaded file
HIDDEN_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv",
               ".cache", "dist", "build", ".next", "target"}


def _roots(ctx):
    roots = [Path(ctx.workdir).resolve(), Path(ctx.home).resolve()]
    if _serve_home(ctx):
        h = Path.home().resolve()
        if h not in roots:
            roots.append(h)
    svc = ctx.service("workspaces")
    if svc:
        for w in svc.list():
            p = Path(w.get("path", ""))
            try:
                rp = p.resolve()
            except OSError:
                continue
            if p.is_dir() and rp not in roots:
                roots.append(rp)
    return roots


SENSITIVE_HOME_DIRS = {".ssh", ".gnupg", ".aws", ".kube", ".vault",
                       ".docker", ".minikube", ".gem", ".subversion"}


def _serve_home(ctx):
    """[webui] serve_home — also serve files under the OS user home (default on)."""
    try:
        return bool(ctx.config.get("webui", "serve_home", 1))
    except Exception:
        return True


def _home_blocked(rp):
    """True when rp sits under user home inside a sensitive directory."""
    try:
        rel = rp.relative_to(Path.home().resolve())
    except ValueError:
        return False
    return any(part in SENSITIVE_HOME_DIRS for part in rel.parts)


def _relative_candidates(ctx, p):
    """Bases tried for a relative path: workdir, repo root, skill roots, custom dirs.

    Skill references are often written relative to a skills root (e.g.
    'offensive-osint/references/recon-stack.md' -> skills/<name>/...)."""
    root = REPO_ROOT
    bases = [Path(ctx.workdir), root,
             root / ".agents" / "skills", root / "skills",
             root / "vendor" / "claude-bughunter" / "skills",
             Path(ctx.home) / "skills", Path.home() / "skills"]
    try:
        custom = ctx.config.get("skills", "custom_dirs", []) or []
        bases.extend(Path(str(d)).expanduser() for d in custom)
    except Exception:
        pass
    out, seen = [], set()
    for b in bases:
        c = b / p
        k = str(c)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


def _resolve_under(ctx, raw):
    """Resolve a user path (absolute or relative) under the allowed roots; None if outside."""
    if not raw:
        return None
    p = Path(str(raw)).expanduser()
    cands = [p] if p.is_absolute() else _relative_candidates(ctx, p)
    for c in cands:
        try:
            rp = c.resolve()
        except OSError:
            continue
        if not (rp.is_file() or rp.is_dir()):
            continue
        if _home_blocked(rp):
            continue
        for r in _roots(ctx):
            try:
                rp.relative_to(r)
                return rp
            except ValueError:
                continue
    return None


def _safe_name(name):
    name = Path(str(name or "file")).name
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name).strip("._") or "file"
    return name[:120]


def _subagent_tree(ctx, sid):
    """Walk session meta.json parent links into a tree rooted at sid."""
    metas = {}
    if ctx.store.dir.exists():
        for d in ctx.store.dir.iterdir():
            if not d.is_dir():
                continue
            f = d / "meta.json"
            if f.exists():
                try:
                    metas[d.name] = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    pass
    kids = {}
    for csid, m in metas.items():
        kids.setdefault(m.get("parent"), []).append((csid, m))

    def node(csid, depth):
        m = metas.get(csid, {})
        out = {"id": csid, "name": m.get("name", csid),
               "depth": depth, "label": m.get("label", ""),
               "status": ("running" if ctx.store.running(csid)
                          else m.get("status", "inactive")),
               "children": []}
        if depth < 8:
            for csid2, m2 in sorted(kids.get(csid, []), key=lambda x: x[1].get("name", "")):
                out["children"].append(node(csid2, depth + 1))
        return out

    return {"id": sid, "name": "lead", "depth": 0, "label": "",
            "status": "running" if ctx.store.running(sid) else "inactive",
            "children": [node(c, 1) for c, _ in
                         sorted(kids.get(sid, []), key=lambda x: x[1].get("name", ""))]}


class WebUI:
    def __init__(self, ctx):
        self.ctx = ctx

    def run(self, host=None, port=None, open_browser=True):
        cfg = self.ctx.config
        host = host or cfg.get("web", "host", "127.0.0.1")
        port = int(port or cfg.get("web", "port", 3090))
        httpd = ThreadingHTTPServer((host, port), _make_handler(self.ctx))
        httpd.daemon_threads = True
        url = f"http://{host}:{port}"
        self.ctx.log(f"web UI: {url} (Ctrl+C to stop)")
        if open_browser:
            threading.Thread(target=_open_later, args=(url,), daemon=True).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            self.ctx.log("shutting down")
        finally:
            httpd.server_close()


def _open_later(url):
    time.sleep(0.7)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def setup(ctx):
    ctx.register_service("webui", WebUI(ctx))


def _make_handler(ctx):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"hotdogs-harness/{__version__}"

        def log_message(self, fmt, *args):
            pass  # quiet

        # -- helpers ------------------------------------------------------
        def _send(self, code, body=b"", ctype="application/json; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

        def _body(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if not length:
                return {}
            if length > 64 * 1024 * 1024:   # hard cap: refuse before reading
                raise ValueError("request body too large (max 64 MB)")
            try:
                parsed = json.loads(self.rfile.read(length) or b"{}")
            except Exception as e:
                raise ValueError("bad JSON body") from e
            if not isinstance(parsed, dict):
                raise ValueError("JSON body must be an object")
            return parsed

        def _static(self, rel):
            root = STATIC.resolve()
            f = (STATIC / rel).resolve()
            if not str(f).startswith(str(root)) or not f.is_file():
                return self._send(404, b"not found", "text/plain; charset=utf-8")
            ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript",
                                                      "text/javascript"):
                ctype += "; charset=utf-8"
            self._send(200, f.read_bytes(), ctype)

        def _sse(self, ev):
            self.wfile.write(("data: " + json.dumps(ev, ensure_ascii=False)
                              + "\n\n").encode("utf-8"))
            self.wfile.flush()

        # -- model registry + discovery (dsh catalog/listing seams) ----------
        def _models_discover(self, body):
            """Search models from an arbitrary provider URL (dsh listing seam):
            GET {base}/models, falling back to {origin}/v1/models."""
            import urllib.request
            url = str(body.get("base_url") or "").strip()
            if not url:
                return self._json({"error": "base_url required"}, 400)
            if not url.startswith(("http://", "https://")):
                return self._json({"error": "base_url must start with http(s)://"}, 400)
            key = (str(body.get("api_key") or "").strip()
                   or str(ctx.config.get("provider", "api_key") or ""))
            parsed = urlparse(url)
            origin = f"{parsed.scheme}://{parsed.netloc}"
            cands = [url.rstrip("/") + "/models"]
            if origin + "/v1/models" not in cands:
                cands.append(origin + "/v1/models")
            last = ""
            for u in cands:
                try:
                    headers = {"Authorization": "Bearer " + key} if key else {}
                    rq = urllib.request.Request(u, headers=headers)
                    with urllib.request.urlopen(rq, timeout=10) as r:
                        d = json.loads(r.read())
                    ids = [m.get("id") for m in (d.get("data") or [])
                           if isinstance(m, dict) and m.get("id")]
                    return self._json({"ok": True, "base_url": url, "tried": u,
                                       "models": ids, "count": len(ids)})
                except Exception as e:
                    last = f"{u} → {type(e).__name__}: {e}"
            return self._json({"ok": False, "base_url": url, "models": [],
                               "error": last[:300]})

        def _models_verify(self, body):
            """Check whether an API key is accepted by the provider (dsh-style):
            GET {base}/models with Bearer key — 200 = valid, 401/403 = rejected.
            Key resolution: explicit body key > registry entry key (by id) >
            provider key (same endpoint only). The key is never echoed back."""
            import urllib.request
            from urllib.error import HTTPError
            p = ctx.config
            akf = "api_" + chr(107) + "ey"
            mid = str(body.get("id") or "").strip()
            base = str(body.get("base_url") or "").strip()
            raw = body.get(akf)
            key = str(raw).strip() if raw is not None else None
            prov_base = str(p.get("provider", "base_url") or "").strip()
            if mid:
                entry = next((e for e in (p.get_top("models") or [])
                              if isinstance(e, dict) and e.get("id") == mid), None)
                if entry:
                    if not base:
                        base = str(entry.get("base_url") or "")
                    if key is None:
                        key = str(entry.get(akf) or "") or None
            if not base:
                base = prov_base
            if not key and base.rstrip("/") == prov_base.rstrip("/"):
                key = str(p.get("provider", akf) or "") or None
            if not base:
                return self._json({"ok": True, "valid": False,
                                   "error": "no provider URL set"})
            if not key:
                return self._json({"ok": True, "valid": False, "no_key": True,
                                   "error": "no API key set for this endpoint"})
            url = base.rstrip("/") + "/models"
            try:
                rq = urllib.request.Request(url, headers={"Authorization": chr(66) + "earer " + key})
                with urllib.request.urlopen(rq, timeout=10) as r:
                    d = json.loads(r.read(500000).decode("utf-8", "replace"))
                n = len([m for m in (d.get("data") or []) if isinstance(m, dict)])
                return self._json({"ok": True, "valid": True, "models": n,
                                   "base_url": base})
            except HTTPError as e:
                if e.code in (401, 403):
                    return self._json({"ok": True, "valid": False, "status": e.code,
                                       "error": "API key rejected (HTTP %d)" % e.code})
                snippet = ""
                try:
                    snippet = e.read(200).decode("utf-8", "replace")
                except Exception:
                    pass
                return self._json({"ok": True, "valid": False, "status": e.code,
                                   "error": ("HTTP %d: %s" % (e.code, snippet))[:250]})
            except Exception as e:
                return self._json({"ok": True, "valid": False,
                                   "error": ("cannot reach %s: %s" % (url, e))[:250]})

        def _san_models(self, entries):
            """Registry entries for API responses — the credential field is
            never exposed; only a boolean 'is set' flag (per-model API
            separation: keys stay server-side in config.toml)."""
            akf = "api_" + chr(107) + "ey"
            out = []
            for e in entries:
                if not isinstance(e, dict):
                    continue
                d = {k: v for k, v in e.items() if k != akf}
                d[akf + "_set"] = bool(e.get(akf))
                out.append(d)
            return out

        def _models_add(self, body):
            from ..config import save_config
            p = ctx.config
            akf = "api_" + chr(107) + "ey"
            mid = str(body.get("id") or "").strip()
            if not mid:
                return self._json({"error": "id required"}, 400)
            reg = [dict(e) for e in (p.get_top("models") or []) if isinstance(e, dict)]
            base = str(body.get("base_url") or "").strip()
            if base and not base.startswith(("http://", "https://")):
                return self._json({"error": "base_url must start with http(s)://"}, 400)
            cur_base = str(p.get("provider", "base_url") or "")
            caps = {}
            for fld, hi in (("context_window", 10000000), ("max_tokens", 1000000)):
                if body.get(fld) is not None:
                    try:
                        v = int(body[fld])
                    except (TypeError, ValueError):
                        return self._json({"error": "bad " + fld}, 400)
                    if not (0 <= v <= hi):
                        return self._json({"error": fld + " out of range"}, 400)
                    caps[fld] = v
            import re as _re
            mods = None
            if body.get("input_modalities") is not None:
                raw = body["input_modalities"]
                items = ([x.strip().lower() for x in raw.split(",")]
                         if isinstance(raw, str) else
                         [str(x).strip().lower() for x in raw]
                         if isinstance(raw, list) else None)
                if items is None or not items or any(m not in ("text", "image") for m in items):
                    return self._json({"error": "input_modalities must be text and/or image"}, 400)
                mods = ",".join(dict.fromkeys(items))
            newkey = None
            if akf in body and body[akf] is not None:
                kv = str(body[akf]).strip()
                if kv:
                    # dsh key validation: printable ASCII, no spaces; refuse
                    # pasted NAME=value environment lines
                    if not _re.fullmatch(r"[\x21-\x7E]+", kv):
                        return self._json({"error": "api key must be printable ASCII, no spaces"}, 400)
                    if _re.match(r"^[A-Z_][A-Z0-9_]*=[^=]", kv):
                        return self._json({"error": "api key looks like a NAME=value env line"}, 400)
                    newkey = kv
            if body.get("update"):
                # per-model API edit: match by id + stored base_url (old_base)
                oldb = str(body.get("old_base") or "")
                for e in reg:
                    if e.get("id") == mid and (e.get("base_url") or "") == oldb:
                        if "name" in body:
                            nm = str(body["name"] or "").strip()
                            if nm:
                                e["name"] = nm
                            else:
                                e.pop("name", None)
                        if body.get("clear_api_key"):
                            e.pop(akf, None)
                        if base:
                            e["base_url"] = base
                        else:
                            e.pop("base_url", None)
                        if newkey:
                            e[akf] = newkey
                        if mods is not None:
                            e["input_modalities"] = mods
                        for fld, v in caps.items():
                            e[fld] = v
                        break
                else:
                    return self._json({"error": "model entry not found"}, 404)
            else:
                for e in reg:
                    if e.get("id") == mid and (e.get("base_url") or cur_base) == (base or cur_base):
                        if body.get("name"):
                            e["name"] = str(body["name"]).strip()
                        for fld, v in caps.items():
                            e[fld] = v
                        break
                else:
                    entry = {"id": mid}
                    if body.get("name"):
                        entry["name"] = str(body["name"]).strip()
                    if base and base != cur_base:
                        entry["base_url"] = base
                    if newkey:
                        entry[akf] = newkey
                    if mods is not None:
                        entry["input_modalities"] = mods
                    entry.update(caps)
                    reg.append(entry)
            p.set_top("models", reg)
            saved = None
            try:
                saved = save_config(p, p.home / "config.toml")
            except Exception:
                pass
            return self._json({"ok": True, "registry": self._san_models(reg),
                               "saved": saved})

        def _models_remove(self, body):
            from ..config import save_config
            p = ctx.config
            mid = str(body.get("id") or "").strip()
            reg = [e for e in (p.get_top("models") or [])
                   if not (isinstance(e, dict) and e.get("id") == mid)]
            p.set_top("models", reg)
            saved = None
            try:
                saved = save_config(p, p.home / "config.toml")
            except Exception:
                pass
            return self._json({"ok": True, "registry": reg, "saved": saved})

        def _models_select(self, body):
            """Registry-aware select: apply the entry's base_url/api_key, save, live-apply."""
            from ..config import save_config
            p = ctx.config
            mid = str(body.get("id") or "").strip()
            if not mid:
                return self._json({"error": "id required"}, 400)
            reg = [dict(e) for e in (p.get_top("models") or []) if isinstance(e, dict)]
            entry = next((e for e in reg if e.get("id") == mid), None)
            base = str(body.get("base_url") or "").strip()
            if entry is None:
                entry = {"id": mid}
                if base:
                    entry["base_url"] = base
                reg.append(entry)
                p.set_top("models", reg)
            elif base and entry.get("base_url") != base:
                entry["base_url"] = base
            akf = "api_key"
            prev_base = str(p.get("provider", "base_url") or "")
            eff_base = str(entry.get("base_url") or prev_base)
            ekey = str(entry.get(akf) or "")
            p.set("provider", "model", mid)
            if eff_base and eff_base != prev_base:
                p.set("provider", "base_url", eff_base)
            # per-model credential separation (dsh parity): the entry key
            # wins; an entry WITHOUT a key on a different endpoint must not
            # inherit the previous model's key — clear instead (no bleed)
            clear = (not ekey) and eff_base != prev_base
            if ekey:
                p.set("provider", akf, ekey)
            elif clear:
                p.set("provider", akf, "")
            llm = ctx.service("llm")
            if llm is not None:
                llm.base_url = str(p.get("provider", "base_url")).rstrip("/")
                llm.model = mid
                if ekey:
                    llm.api_key = ekey
                elif clear:
                    llm.api_key = ""
            saved = None
            try:
                saved = save_config(p, p.home / "config.toml")
            except Exception:
                pass
            return self._json({"ok": True, "model": mid, "base_url": eff_base,
                               "registry": reg, "saved": saved})

        def _settings(self, body):
            """Live settings update (dsh-style: usable without restart)."""
            from ..config import save_config
            p = ctx.config
            changed = False
            if body.get("base_url"):
                p.set("provider", "base_url", str(body["base_url"]).strip())
                changed = True
            if body.get("model"):
                mid = str(body["model"]).strip()
                p.set("provider", "model", mid)
                changed = True
                # registry-aware: a known model may carry its own provider URL/key
                akf = "api_key"
                entry = next((e for e in (p.get_top("models") or [])
                              if isinstance(e, dict) and e.get("id") == mid), None)
                if entry:
                    prev_base = str(p.get("provider", "base_url") or "")
                    eb = str(entry.get("base_url") or "")
                    ekey = str(entry.get(akf) or "")
                    if eb:
                        p.set("provider", "base_url", eb)
                    # credential separation (dsh parity): entry key wins;
                    # a no-key entry on a different endpoint clears the old key
                    if ekey:
                        p.set("provider", akf, ekey)
                    elif eb and eb != prev_base:
                        p.set("provider", akf, "")
            if body.get("api_key"):
                p.set("provider", "api_key", str(body["api_key"]))
                changed = True
            if body.get("temperature") is not None:
                try:
                    p.set("agent", "temperature", float(body["temperature"]))
                    changed = True
                except (TypeError, ValueError):
                    return self._json({"error": "bad temperature"}, 400)
            if body.get("mode") in ("standard", "minimal", "creative"):
                p.set("agent", "mode", body["mode"])
                changed = True
            if body.get("think_level") in ("auto", "off", "none", "minimal",
                                            "low", "medium", "high", "xhigh", "max"):
                p.set("agent", "think_level", body["think_level"])
                changed = True
            if body.get("max_steps"):
                try:
                    p.set("agent", "max_steps", int(body["max_steps"]))
                    changed = True
                except (TypeError, ValueError):
                    return self._json({"error": "bad max_steps"}, 400)
            if body.get("approvals_policy") in ("auto", "ask", "never"):
                p.set("approvals", "policy", body["approvals_policy"])
                changed = True
            for key, section, field, lo, hi in (
                ("approvals_timeout", "approvals", "timeout", 5, 3600),
                ("compaction_max_events", "compaction", "max_events", 10, 100000),
                ("compaction_keep_user_turns", "compaction", "keep_user_turns", 1, 100),
                ("context_window", "agent", "context_window", 0, 10000000),
                ("max_tokens", "agent", "max_tokens", 0, 1000000),
            ):
                if body.get(key) is not None:
                    try:
                        v = int(body[key])
                    except (TypeError, ValueError):
                        return self._json({"error": "bad " + key}, 400)
                    if not (lo <= v <= hi):
                        return self._json({"error": key + " out of range"}, 400)
                    p.set(section, field, v)
                    changed = True
            if body.get("compaction_threshold_percent") is not None:
                try:
                    v = float(body["compaction_threshold_percent"])
                except (TypeError, ValueError):
                    return self._json({"error": "bad compaction_threshold_percent"}, 400)
                if v != 0 and not (0.05 <= v <= 0.95):
                    return self._json({"error": "compaction_threshold_percent out of range"}, 400)
                p.set("compaction", "threshold_percent", v)
            if body.get("serve_home") is not None:
                v = body["serve_home"]
                if not isinstance(v, (bool, int)):
                    return self._json({"error": "bad serve_home"}, 400)
                p.set("webui", "serve_home", 1 if v else 0)
                changed = True
            if body.get("subagents_max_parallel") is not None:
                try:
                    v = int(body["subagents_max_parallel"])
                except (TypeError, ValueError):
                    return self._json({"error": "bad subagents_max_parallel"}, 400)
                if not (1 <= v <= 16):
                    return self._json({"error": "subagents_max_parallel out of range"}, 400)
                p.set("subagents", "max_parallel", v)
                changed = True
            if body.get("subagents_max_depth") is not None:
                try:
                    v = int(body["subagents_max_depth"])
                except (TypeError, ValueError):
                    return self._json({"error": "bad subagents_max_depth"}, 400)
                if not (1 <= v <= 4):
                    return self._json({"error": "subagents_max_depth out of range"}, 400)
                p.set("subagents", "max_depth", v)
                changed = True
            if body.get("subagents_allowed_models") is not None:
                raw = body["subagents_allowed_models"]
                if isinstance(raw, str):
                    items = [x.strip() for x in raw.split(",")]
                elif isinstance(raw, list):
                    items = [str(x).strip() for x in raw]
                else:
                    return self._json({"error": "bad subagents_allowed_models"}, 400)
                items = [x for x in items if x]
                for x in items:
                    if len(x) > 128 or any(c in x for c in ',\n"'):
                        return self._json({"error": "bad subagents_allowed_models entry"}, 400)
                p.set("subagents", "allowed_models", ",".join(dict.fromkeys(items)))
                changed = True
            if body.get("subagents_default_model") is not None:
                dm = str(body["subagents_default_model"] or "").strip()
                if len(dm) > 128 or any(c in dm for c in ',\n"'):
                    return self._json({"error": "bad subagents_default_model"}, 400)
                p.set("subagents", "default_model", dm)
                changed = True
            if body.get("language") is not None:
                s = str(body["language"] or "").strip().lower()
                table = {
                    "": "", "auto": "", "match": "", "default": "",
                    "english": "English", "en": "English", "eng": "English", "อังกฤษ": "English",
                    "thai": "Thai", "th": "Thai", "ไทย": "Thai",
                    "chinese": "Chinese", "zh": "Chinese", "中文": "Chinese", "จีน": "Chinese",
                }
                if s not in table:
                    return self._json({"error": "bad language — use auto, English, Thai or Chinese"}, 400)
                p.set("agent", "language", table[s])
                changed = True
            if not changed:
                return self._json({"ok": True, "note": "nothing changed"})
            # live-apply the model adapter
            llm = ctx.service("llm")
            if llm is not None:
                llm.base_url = str(p.get("provider", "base_url")).rstrip("/")
                llm.model = p.get("provider", "model")
                llm.api_key = str(p.get("provider", "api_key") or "")
                llm.temperature = float(p.get("agent", "temperature", 0.6))
            saved = None
            try:
                saved = save_config(p, p.home / "config.toml")
            except Exception as e:
                ctx.log(f"settings save failed: {e}")
            ctx.emit("settings/updated")
            return self._json({"ok": True, "saved": saved})

        # -- GET -----------------------------------------------------------
        def do_GET(self):
            u = urlparse(self.path)
            path = u.path
            query = parse_qs(u.query)
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/api/state":
                p = ctx.config
                return self._json({
                    "name": "hotdogs-harness", "version": __version__,
                    "model": p.get("provider", "model"),
                    "base_url": p.get("provider", "base_url"),
                    "tools": ctx.tools.names(),
                    "workdir": str(ctx.workdir), "home": str(ctx.home),
                    "approval_policy": p.get("approvals", "policy", "auto"),
                    "think_level": p.get("agent", "think_level", "auto"),
                    "commands": sorted(ctx.commands),
                })
            if path == "/api/commands":
                return self._json({"commands": [
                    {"name": n, "description": d.get("description", ""),
                     "input": d.get("input", "")}
                    for n, d in sorted(ctx.commands.items())]})
            if path == "/api/models":
                # dsh-style catalog: live provider models + user registry
                p = ctx.config
                reg = self._san_models(p.get_top("models") or [])
                cw, mt = p.model_capacity()
                try:
                    ms = ctx.llm().models()
                    ids = [m.get("id") for m in ms if isinstance(m, dict) and m.get("id")]
                    return self._json({"models": ids,
                                       "current": p.get("provider", "model"),
                                       "base_url": p.get("provider", "base_url"),
                                       "registry": reg,
                                       "context_window": cw,
                                       "max_tokens": mt,
                                       "ctx_cfg": p.get("agent", "context_window", 0),
                                       "mt_cfg": p.get("agent", "max_tokens", 0)})
                except Exception as e:
                    return self._json({"models": [], "error": str(e)[:200],
                                       "current": p.get("provider", "model"),
                                       "base_url": p.get("provider", "base_url"),
                                       "registry": reg,
                                       "context_window": cw,
                                       "max_tokens": mt,
                                       "ctx_cfg": p.get("agent", "context_window", 0),
                                       "mt_cfg": p.get("agent", "max_tokens", 0)})
            if path == "/api/sessions":
                try:
                    from ..prompt import build_system_prompt
                    from ..session import text_tokens
                    sys_tok = text_tokens(build_system_prompt(ctx))
                except Exception:
                    sys_tok = 0
                return self._json({"sessions": ctx.store.list(), "system_tokens": sys_tok})
            if path == "/api/workspaces":
                svc = ctx.service("workspaces")
                if not svc:
                    return self._json({"error": "workspaces plugin disabled"}, 400)
                return self._json({"workspaces": svc.list(),
                                   "default_workdir": str(ctx.workdir)})
            if path == "/api/skills":
                svc = ctx.service("skills")
                items = []
                if svc:
                    for name in sorted(svc.index):
                        s = svc.index[name]
                        items.append({"name": name,
                                      "description": s["description"]})
                return self._json({"skills": items})
            m = re.match(r"^/api/skills/([^/]+)$", path)
            if m:
                svc = ctx.service("skills")
                if not svc:
                    return self._json({"error": "skills plugin disabled"}, 400)
                svc.reload()
                s = svc.index.get(m.group(1))
                if not s:
                    return self._json({"error": "skill not found"}, 404)
                text = Path(s["path"]).read_text(encoding="utf-8", errors="replace")
                return self._json({"name": s["name"],
                                   "description": s["description"],
                                   "text": text})
            if path == "/api/memory":
                svc = ctx.service("memory")
                if not svc:
                    return self._json({"error": "memory plugin disabled"}, 400)
                return self._json({"memory": svc.read("memory"), "user": svc.read("user"),
                                   "budget": svc.budget})
            if path == "/api/settings":
                p = ctx.config
                key = p.get("provider", "api_key", "") or ""
                return self._json({
                    "base_url": p.get("provider", "base_url"),
                    "model": p.get("provider", "model"),
                    "api_key_set": bool(key),
                    "temperature": p.get("agent", "temperature"),
                    "mode": p.get("agent", "mode"),
                    "think_level": p.get("agent", "think_level", "auto"),
                    "max_steps": p.get("agent", "max_steps"),
                    "context_window": p.get("agent", "context_window", 0),
                    "max_tokens": p.get("agent", "max_tokens", 0),
                    "approvals_policy": p.get("approvals", "policy", "auto"),
                    "approvals_timeout": p.get("approvals", "timeout", 300),
                    "compaction_max_events": p.get("compaction", "max_events", 120),
                    "compaction_keep_user_turns": p.get("compaction", "keep_user_turns", 6),
                    "compaction_threshold_percent": float(p.get("compaction", "threshold_percent", 0) or 0),
                    "compaction_trigger_pct": (float(p.get("compaction", "threshold_percent", 0) or 0)
                        or (0.50 if int(p.get("agent", "context_window", 0) or 0) >= 512000 else 0.75)),
                    "serve_home": 1 if _serve_home(ctx) else 0,
                    "language": p.get("agent", "language", "") or "",
                    "subagents_max_parallel": p.get("subagents", "max_parallel", 4),
                    "subagents_max_depth": p.get("subagents", "max_depth", 2),
                    "subagents_allowed_models": [m.strip() for m in str(
                        p.get("subagents", "allowed_models", "") or ""
                    ).split(",") if m.strip()],
                    "subagents_default_model": p.get("subagents", "default_model", "") or "",
                })
            m = re.match(r"^/api/sessions/([^/]+)/history$", path)
            if m:
                s = ctx.store.open(m.group(1))
                if not s:
                    return self._json({"error": "session not found"}, 404)
                return self._json({"id": s.id,
                                  "events": [e for e in s.events
                                             if e.get("type") in DURABLE]})
            m = re.match(r"^/api/sessions/([^/]+)/stream$", path)
            if m:
                return self._stream(m.group(1),
                                    int((query.get("after") or ["0"])[0]))
            # -- dsh-style file surface ------------------------------------
            if path == "/api/file":
                raw = (query.get("path") or [""])[0]
                rp = _resolve_under(ctx, raw)
                if rp is None or not rp.is_file():
                    return self._json({"error": "file not found or outside "
                                                "workdir/home"}, 404)
                if rp.stat().st_size > MAX_SERVE:
                    return self._json({"error": "file too large"}, 413)
                ext = rp.suffix.lower()
                if ext in IMAGE_EXT:
                    ctype = {"svg": "image/svg+xml"}.get(ext.lstrip("."),
                                                         mimetypes.guess_type(str(rp))[0] or "image/" + ext.lstrip("."))
                elif ext in TEXT_EXT:
                    ctype = "text/plain; charset=utf-8"
                elif ext in MEDIA_MIME:
                    ctype = MEDIA_MIME[ext]
                else:
                    ctype = "application/octet-stream"
                return self._send(200, rp.read_bytes(), ctype)
            if path == "/api/files":
                raw = (query.get("dir") or [""])[0] or str(ctx.workdir)
                rp = _resolve_under(ctx, raw)
                if rp is None or not rp.is_dir():
                    return self._json({"error": "dir not found or outside "
                                                "workdir/home"}, 404)
                entries = []
                try:
                    for e in sorted(rp.iterdir(),
                                    key=lambda x: (not x.is_dir(),
                                                   x.name.lower())):
                        if e.name.startswith(".") or e.name in HIDDEN_DIRS:
                            continue
                        try:
                            st = e.stat()
                        except OSError:
                            continue
                        entries.append({"name": e.name, "path": str(e),
                                        "is_dir": e.is_dir(),
                                        "size": st.st_size})
                        if len(entries) >= 500:
                            break
                except OSError as ex:
                    return self._json({"error": str(ex)}, 400)
                return self._json({"dir": str(rp), "entries": entries})
            if path == "/api/files/search":
                q = (query.get("q") or [""])[0].strip().lower()
                limit = min(int((query.get("limit") or ["20"])[0]), 50)
                found = []
                base = Path(ctx.workdir)
                scanned = 0
                if q:
                    stack = [base]
                    while stack and len(found) < limit and scanned < 20000:
                        d = stack.pop()
                        try:
                            for e in sorted(d.iterdir()):
                                scanned += 1
                                if e.name in HIDDEN_DIRS or e.name.startswith("."):
                                    continue
                                if e.is_dir():
                                    stack.append(e)
                                    continue
                                if q in e.name.lower():
                                    found.append({"name": e.name,
                                                  "path": str(e)})
                                    if len(found) >= limit:
                                        break
                        except OSError:
                            continue
                return self._json({"results": found})
            if path == "/api/subagents":
                sid = (query.get("sid") or [""])[0]
                if not sid:
                    return self._json({"error": "sid required"}, 400)
                if not (ctx.store.dir / sid).exists():
                    return self._json({"error": "session not found"}, 404)
                # dsh lineage: when the current session is a child, root the
                # tree at the topmost ancestor so its siblings are visible
                root = sid
                guard = set()
                while root not in guard:
                    guard.add(root)
                    mf = ctx.store.dir / root / "meta.json"
                    try:
                        m = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else {}
                    except Exception:
                        m = {}
                    p = m.get("parent")
                    if p and (ctx.store.dir / p).exists():
                        root = p
                    else:
                        break
                tree = _subagent_tree(ctx, root)
                tree["current"] = sid
                return self._json(tree)
            m = re.match(r"^/api/sessions/([^/]+)/approvals$", path)
            if m:
                return self._json({"pending": ctx.store.pending_approvals(m.group(1))})
            m = re.match(r"^/api/sessions/([^/]+)/export$", path)
            if m:
                s = ctx.store.open(m.group(1))
                if not s:
                    return self._json({"error": "session not found"}, 404)
                try:
                    body = s.path.read_bytes()
                except OSError as e:
                    return self._json({"error": str(e)}, 500)
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                self.send_header("Content-Disposition",
                                 f'attachment; filename="{s.id}.jsonl"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
            return self._send(404, b"not found", "text/plain; charset=utf-8")

        def _stream(self, sid, after):
            s = ctx.store.open(sid)
            if not s:
                return self._json({"error": "session not found"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = None
            try:
                for ev in s.events:
                    if ev.get("seq", 0) >= after:
                        self._sse(ev)
                q = ctx.store.subscribe(sid)
                # truth check: a replayed turn/start must not leave the client
                # stuck "running" when the thread is dead (or another session's
                # state leaked in) — the server is the source of truth here.
                self._sse({"type": "turn/state", "running": bool(ctx.store.running(sid))})
                while True:
                    try:
                        ev = q.get(timeout=15)
                        self._sse(ev)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                if q is not None:
                    ctx.store.unsubscribe(sid, q)

        # -- POST -----------------------------------------------------------
        def do_POST(self):
            path = urlparse(self.path).path
            try:
                body = self._body()
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            if path == "/api/sessions":
                cwd = str(body.get("cwd") or "").strip() or None
                if cwd:
                    p = Path(cwd).expanduser()
                    if not p.is_dir():
                        return self._json({"error": f"cwd is not a directory: {cwd}"}, 400)
                    cwd = str(p.resolve())
                s = ctx.store.create(body.get("id"), cwd=cwd)
                return self._json({"id": s.id, "cwd": s.cwd})
            if path == "/api/workspaces":
                svc = ctx.service("workspaces")
                if not svc:
                    return self._json({"error": "workspaces plugin disabled"}, 400)
                r = svc.create(body.get("path"), body.get("title"))
                if r.get("error"):
                    return self._json({"error": r["error"]}, 400)
                return self._json({"workspace": r["workspace"],
                                   "created": r["created"]})
            m = re.match(r"^/api/workspaces/([^/]+)/rename$", path)
            if m:
                svc = ctx.service("workspaces")
                if not svc:
                    return self._json({"error": "workspaces plugin disabled"}, 400)
                r = svc.rename(m.group(1), body.get("title"))
                if r.get("error"):
                    return self._json({"error": r["error"]}, 400)
                return self._json({"workspace": r["workspace"]})
            m = re.match(r"^/api/workspaces/([^/]+)/delete$", path)
            if m:
                svc = ctx.service("workspaces")
                if not svc:
                    return self._json({"error": "workspaces plugin disabled"}, 400)
                r = svc.delete(m.group(1))
                if r.get("error"):
                    return self._json({"error": r["error"]}, 404)
                return self._json(r)
            if path == "/api/models/discover":
                return self._models_discover(body)
            if path == "/api/models/remove":
                return self._models_remove(body)
            if path == "/api/models/select":
                return self._models_select(body)
            if path == "/api/models/verify":
                return self._models_verify(body)
            if path == "/api/models":
                return self._models_add(body)
            m = re.match(r"^/api/sessions/([^/]+)/message$", path)
            if m:
                sid = m.group(1)
                s = ctx.store.open(sid) or ctx.store.create(sid)
                text = (body.get("text") or "").strip()
                atts = body.get("attachments") or []
                if not text and not atts:
                    return self._json({"error": "empty message"}, 400)
                if ctx.store.running(sid):
                    return self._json({"error": "session busy"}, 409)
                if atts:
                    lines = []
                    for a in atts[:20]:
                        kind = "image" if a.get("is_image") else "file"
                        lines.append(f"- {kind}: {a.get('path') or '?'} "
                                     f"({a.get('name') or '?'}, "
                                     f"{a.get('size', '?')} bytes)")
                    text = ("[User uploaded attachments — inspect them with "
                            "read_file/list_dir as needed]\n"
                            + "\n".join(lines) + "\n\n" + text)
                ctx.store.set_running(sid, True)

                def work():
                    try:
                        agent = Agent(ctx, s)
                        # events reach the UI through session broadcasts
                        for _ev in agent.run(text):
                            pass
                    except Exception as e:
                        ctx.log(f"agent error in session {sid}: {e}")
                    finally:
                        ctx.store.set_running(sid, False)

                threading.Thread(target=work, daemon=True).start()
                return self._json({"ok": True, "id": sid})
            m = re.match(r"^/api/sessions/([^/]+)/cancel$", path)
            if m:
                ctx.store.cancel(m.group(1))
                return self._json({"ok": True})
            m = re.match(r"^/api/sessions/([^/]+)/approve$", path)
            if m:
                rid = body.get("request_id")
                decision = body.get("decision")
                if decision not in ("allowed-once", "rejected"):
                    return self._json({"error": "decision must be "
                                                "allowed-once|rejected"}, 400)
                ok = ctx.store.decide_approval(rid, decision)
                return self._json({"ok": ok}, 200 if ok else 404)
            m = re.match(r"^/api/sessions/([^/]+)/answer$", path)
            if m:
                rid = body.get("request_id") or body.get("req_id")
                answers = body.get("answers")
                if not rid or not isinstance(answers, list):
                    return self._json({"error": "request_id and answers[] required"}, 400)
                ok = ctx.store.decide_question(rid, answers)
                return self._json({"ok": ok}, 200 if ok else 404)
            m = re.match(r"^/api/sessions/([^/]+)/policy$", path)
            if m:
                pol = str(body.get("policy") or "").lower()
                if pol not in ("auto", "ask", "never"):
                    return self._json({"error": "policy must be "
                                                "auto|ask|never"}, 400)
                s = ctx.store.open(m.group(1)) or ctx.store.create(m.group(1))
                s.emit("approval/policy", policy=pol)
                return self._json({"ok": True, "policy": pol})
            m = re.match(r"^/api/sessions/([^/]+)/command$", path)
            if m:
                sid = m.group(1)
                s = ctx.store.open(sid) or ctx.store.create(sid)
                name = str(body.get("name") or "").strip().lower().lstrip("/")
                cmd = ctx.commands.get(name)
                if not cmd:
                    return self._json({"error": f"unknown command /{name}",
                                       "available": sorted(ctx.commands)}, 404)
                try:
                    result = cmd["handler"](ctx, s, body.get("args") or "")
                except Exception as e:
                    result = f"ERROR: {type(e).__name__}: {e}"
                s.emit("command/run", name=name,
                       args=str(body.get("args") or "")[:500], result=result)
                return self._json({"ok": True, "result": result})
            m = re.match(r"^/api/sessions/([^/]+)/compact$", path)
            if m:
                from ..agent import run_compaction
                s = ctx.store.open(m.group(1))
                if not s:
                    return self._json({"error": "session not found"}, 404)
                return self._json({"ok": True,
                                   **run_compaction(ctx, s, manual=True)})
            m = re.match(r"^/api/sessions/([^/]+)/fork$", path)
            if m:
                s = ctx.store.fork(m.group(1), body.get("at_seq"))
                if not s:
                    return self._json({"error": "session not found"}, 404)
                return self._json({"id": s.id})
            m = re.match(r"^/api/sessions/([^/]+)/rename$", path)
            if m:
                if not ctx.store.set_title(m.group(1), body.get("title", "")):
                    return self._json({"error": "session not found"}, 404)
                return self._json({"ok": True})
            m = re.match(r"^/api/sessions/([^/]+)/delete$", path)
            if m:
                sid = m.group(1)
                if ctx.store.running(sid):
                    return self._json({"error": "session busy"}, 409)
                if not ctx.store.delete(sid):
                    return self._json({"error": "session not found"}, 404)
                return self._json({"ok": True})
            if path == "/api/settings":
                return self._settings(body)
            if path == "/api/upload":
                import base64 as _b64
                name = _safe_name(body.get("name"))
                data = body.get("data") or body.get("data_b64") or ""
                if not data:
                    return self._json({"error": "missing file data"}, 400)
                try:
                    raw = _b64.b64decode(data, validate=False)
                except Exception:
                    return self._json({"error": "invalid base64"}, 400)
                if len(raw) > MAX_UPLOAD:
                    return self._json({"error": "file too large (max 20 MB)"},
                                      413)
                sid = _safe_name(body.get("sid") or "inbox")
                updir = Path(ctx.home) / "uploads" / sid
                updir.mkdir(parents=True, exist_ok=True)
                dest = updir / name
                n = 1
                while dest.exists():
                    stem, dot, ext = name.partition(".")
                    dest = updir / f"{stem}-{n}{dot}{ext}" if dot else \
                        updir / f"{name}-{n}"
                    n += 1
                dest.write_bytes(raw)
                return self._json({
                    "ok": True, "name": dest.name, "path": str(dest),
                    "size": len(raw),
                    "is_image": dest.suffix.lower() in IMAGE_EXT,
                })
            if path == "/api/memory":
                svc = ctx.service("memory")
                if not svc:
                    return self._json({"error": "memory plugin disabled"}, 400)
                res = svc.write(body.get("target", "memory"), body.get("text", ""))
                if res.startswith("ERROR"):
                    return self._json({"error": res}, 400)
                return self._json({"ok": True, "result": res})
            if path == "/api/skills/reload":
                svc = ctx.service("skills")
                if svc:
                    svc.reload()
                return self._json({"ok": True})
            return self._send(404, b"not found", "text/plain; charset=utf-8")

    return Handler
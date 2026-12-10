"""SDK surface: JSON-RPC 2.0 over stdio (dsh-sdk / Codex App Server idea).

Protocolizing the harness: one core loop, driveable by editors, orchestrators
and other agents. Run with: hd sdk

Request:  {"jsonrpc":"2.0","id":1,"method":"session.send","params":{...}}
Response: {"jsonrpc":"2.0","id":1,"result":{...}}  or {"error":{"code","message"}}
Events:   {"jsonrpc":"2.0","method":"notifications/event","params":{...}}

Methods: initialize, session.create/list/history/send/cancel/fork,
tools.list, config.get, shutdown.
"""
import json
import sys
import threading

from . import __version__
from .agent import Agent


def serve(ctx):
    wlock = threading.Lock()

    def send(obj):
        with wlock:
            sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    def ok(id_, result):
        send({"jsonrpc": "2.0", "id": id_, "result": result})

    def err(id_, code, message):
        send({"jsonrpc": "2.0", "id": id_,
              "error": {"code": code, "message": str(message)}})

    def notify(sid, ev):
        send({"jsonrpc": "2.0", "method": "notifications/event",
              "params": {"sessionId": sid, "event": ev}})

    def dispatch(id_, method, params):
        params = params or {}
        store = ctx.store
        if method == "initialize":
            ok(id_, {"name": "hotdogs-harness", "version": __version__,
                     "model": ctx.config.get("provider", "model"),
                     "tools": ctx.tools.names(),
                     "modes": ["standard", "minimal", "creative"]})
        elif method == "session.create":
            s = store.create(params.get("id"))
            ok(id_, {"sessionId": s.id})
        elif method == "session.list":
            ok(id_, {"sessions": store.list()})
        elif method == "session.history":
            s = store.open(params.get("sessionId", ""))
            if s is None:
                err(id_, 404, "session not found")
            else:
                ok(id_, {"sessionId": s.id, "events": s.events})
        elif method == "session.send":
            sid = params.get("sessionId", "")
            text = (params.get("text") or "").strip()
            s = (store.open(sid) if sid else None) or store.create()
            if not text:
                err(id_, 400, "empty text")
                return
            if store.running(s.id):
                err(id_, 409, "session busy")
                return
            store.set_running(s.id, True)

            def work():
                try:
                    agent = Agent(ctx, s)
                    for ev in agent.run(text):
                        notify(s.id, ev)
                except Exception as e:
                    notify(s.id, {"type": "turn/error", "error": str(e)})
                finally:
                    store.set_running(s.id, False)

            threading.Thread(target=work, daemon=True).start()
            ok(id_, {"accepted": True, "sessionId": s.id})
        elif method == "session.cancel":
            store.cancel(params.get("sessionId", ""))
            ok(id_, {"ok": True})
        elif method == "session.fork":
            s = store.fork(params.get("sessionId", ""), params.get("atSeq"))
            if s is None:
                err(id_, 404, "session not found")
            else:
                ok(id_, {"sessionId": s.id})
        elif method == "tools.list":
            ok(id_, {"tools": [{"name": n, "description": ctx.tools.get(n).description,
                                "readonly": ctx.tools.get(n).readonly}
                               for n in ctx.tools.names()]})
        elif method == "config.get":
            p = ctx.config
            ok(id_, {"provider": {"base_url": p.get("provider", "base_url"),
                                  "model": p.get("provider", "model")},
                     "agent": {"mode": p.get("agent", "mode"),
                               "max_steps": p.get("agent", "max_steps")}})
        elif method == "shutdown":
            ok(id_, {"ok": True})
            raise SystemExit(0)
        else:
            err(id_, -32601, f"method not found: {method}")

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        id_ = req.get("id")
        try:
            dispatch(id_, req.get("method", ""), req.get("params"))
        except SystemExit:
            break
        except Exception as e:
            if id_ is not None:
                err(id_, -32000, f"{type(e).__name__}: {e}")
"""Tool registry + guarded execution pipeline.

Pipeline (dsh-style): tools/pre-execute -> execute -> tools/post-execute.
Oversized outputs are truncated and offloaded to disk so they can never
poison the model's context — the full text stays readable via read_file.
"""
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict


@dataclass
class Tool:
    name: str
    description: str
    parameters: Dict[str, Any]   # JSON schema
    func: Callable[..., str]     # func(ctx, **kwargs) -> str
    readonly: bool = False       # read-only tools may run in parallel
    plugin: str = ""


class ToolRegistry:
    def __init__(self, ctx):
        self.ctx = ctx
        self._tools = {}
        self.filter = None   # None = all allowed; set = whitelist (modes plugin)

    def register(self, tool: Tool):
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name):
        return self._tools.get(name)

    def names(self):
        return sorted(self._tools)

    def allowed(self, name):
        return self.filter is None or name in self.filter

    def schemas(self):
        out = []
        for name in self.names():
            if not self.allowed(name):
                continue
            t = self._tools[name]
            out.append({
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            })
        return out

    def execute(self, name, args, call_id=None):
        tool = self._tools.get(name)
        if tool is None:
            return (f"ERROR: unknown tool '{name}'. "
                    f"Available tools: {', '.join(self.names())}")
        if not self.allowed(name):
            allowed = sorted(self.filter) if self.filter is not None else []
            return (f"ERROR: tool '{name}' is disabled by the current mode. "
                    f"Allowed: {', '.join(allowed)}")
        self.ctx.emit("tools/pre-execute", name=name, args=args, call_id=call_id)
        t0 = time.time()
        try:
            result = tool.func(self.ctx, **(args or {}))
            if not isinstance(result, str):
                result = str(result)
        except Exception as e:
            # honest failures: say what broke and nudge a valid retry
            result = f"ERROR: {type(e).__name__}: {e} — fix the arguments and retry a valid call"
        duration = time.time() - t0
        limit = int(self.ctx.config.get("limits", "max_tool_output", 20000))
        if len(result) > limit:
            path = self.ctx.store.offload_output(self.ctx.current_session_id, name, result)
            # rea-style token window in the notice (chars÷4 estimate, same as
            # Session.estimate_tokens) so the model knows what it is missing
            total_tok = len(result) // 4
            shown_tok = limit // 4
            result = (result[:limit]
                      + f"\n...[TRUNCATED: showing first ~{shown_tok:,} of ~{total_tok:,} tokens "
                      + f"({len(result) - limit:,} more chars). "
                      + f"Full output saved to {path} — read it with read_file if needed]")
        self.ctx.emit("tools/post-execute", name=name, call_id=call_id,
                      duration=round(duration, 3), result_len=len(result))
        return result
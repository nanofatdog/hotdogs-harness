"""Model adapter plugin: registers ctx.llm from config [provider].

Like dsh, the model adapter is just another plugin — swap it (or point it at
any OpenAI-compatible server) without touching the loop.
"""
from ..llm import LLM


def setup(ctx):
    base = ctx.config.get("provider", "base_url")
    model = ctx.config.get("provider", "model")
    if not base or not model:
        ctx.log("llm_openai: [provider] base_url/model not configured — LLM disabled")
        return
    ctx.register_service("llm", LLM(
        base_url=base,
        api_key=ctx.config.get("provider", "api_key", "") or "",
        model=model,
        temperature=float(ctx.config.get("agent", "temperature", 0.6)),
    ))
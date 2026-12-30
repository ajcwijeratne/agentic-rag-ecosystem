"""OpenAI request parameters that differ by model generation."""

from __future__ import annotations


def token_limit(model_id: str, limit: int) -> dict[str, int]:
    """The output-token limit under the name the model accepts.

    GPT-4.x and older take `max_tokens`. Newer families (GPT-5, GPT-6, o-series)
    reject it with a 400 and need `max_completion_tokens` instead.
    """
    m = (model_id or "").lower()
    legacy = m.startswith(("gpt-3", "gpt-4"))
    return {"max_tokens": limit} if legacy else {"max_completion_tokens": limit}

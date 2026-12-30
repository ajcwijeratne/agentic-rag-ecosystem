"""
Unified Multi-LLM Caller
=========================
Single async function `call_model()` that routes to any provider:
  • Ollama    (local)
  • Anthropic (Claude)
  • OpenAI    (GPT)
  • Google    (Gemini)
  • DeepSeek  (OpenAI-compatible endpoint)

Also exposes `stream_model()` — an async generator that yields string chunks
from any provider for use with SSE streaming endpoints.

Returns a standardised LLMResponse regardless of provider.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, AsyncGenerator

import httpx

from common.openai_params import token_limit
from .llm_registry import ModelSpec, MODELS
from .token_optimizer import OptimizationResult, pick_model, rough_token_count


# ─────────────────────────────────────────────────────────────────────────────
# Response schema
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class LLMResponse:
    content:        str
    model_key:      str
    model_label:    str
    provider:       str
    input_tokens:   int
    output_tokens:  int
    cost_usd:       float
    latency_ms:     int
    task_type:      str
    error:          str | None = None


# ─────────────────────────────────────────────────────────────────────────────
# Provider callers & timeout helpers
# ─────────────────────────────────────────────────────────────────────────────

def _ollama_options() -> dict:
    """Options sent with every Ollama call. Without num_ctx Ollama uses its
    small default and silently drops the start of a long prompt."""
    try:
        num_ctx = max(2048, int(os.getenv("OLLAMA_NUM_CTX", "8192")))
    except ValueError:
        num_ctx = 8192
    return {"num_ctx": num_ctx}


def _ollama_timeout() -> float:
    try:
        return float(os.getenv("OLLAMA_TIMEOUT_S", "120"))
    except ValueError:
        return 120.0


def _cloud_timeout() -> float:
    try:
        return float(os.getenv("LLM_TIMEOUT_S", "90"))
    except ValueError:
        return 90.0


def _ollama_think() -> bool | None:
    """Reasoning setting sent to Ollama.

    OLLAMA_THINK=0 (default) sends think:false, so a model that can reason
    (qwen3 and similar) answers directly instead of spending minutes on CPU
    writing hidden reasoning. 1 sends think:true. "auto" sends nothing and
    leaves it to the model. Models that cannot reason accept think:false.
    """
    raw = os.getenv("OLLAMA_THINK", "0").strip().lower()
    if raw in ("auto", ""):
        return None
    return raw in ("1", "true", "yes", "on")


def _ollama_payload(model_id: str, messages: list[dict], stream: bool, think: bool | None) -> dict:
    payload = {
        "model": model_id, "messages": messages, "stream": stream,
        "options": _ollama_options(),
        "keep_alive": os.getenv("OLLAMA_KEEP_ALIVE", "30m"),
    }
    if think is not None:
        payload["think"] = think
    return payload


def _rejects_think(resp: "httpx.Response") -> bool:
    """True when Ollama refused the request because of the think field
    (an older server, or a model that does not take it)."""
    if resp.status_code != 400:
        return False
    try:
        return "think" in resp.text.lower()
    except Exception:
        return False


_THINK_CLOSE = "</think>"


def _strip_reasoning(content: str) -> str:
    """Remove reasoning a model wrote into its answer.

    A reasoning-only model (for example qwen3:4b, which is
    Qwen3-4B-Thinking-2507) ignores think:false and writes its reasoning into
    the reply, ending it with </think>. Without this, that reasoning would be
    stored as memory or shown as the answer. Keep only what follows the last
    closing tag.
    """
    if not content or _THINK_CLOSE not in content:
        return content
    return content.rsplit(_THINK_CLOSE, 1)[1].strip()


async def _call_ollama(model_id: str, system: str, user: str, history: list[dict]) -> tuple[str, int, int]:
    base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.extend(history)
    messages.append({"role": "user", "content": user})

    think = _ollama_think()
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base}/api/chat",
            json=_ollama_payload(model_id, messages, False, think),
            timeout=_ollama_timeout(),
        )
        if think is not None and _rejects_think(resp):
            resp = await client.post(
                f"{base}/api/chat",
                json=_ollama_payload(model_id, messages, False, None),
                timeout=_ollama_timeout(),
            )
        resp.raise_for_status()
        data = resp.json()

    content      = _strip_reasoning(data["message"]["content"])
    input_tok    = data.get("prompt_eval_count", rough_token_count(user + system))
    output_tok   = data.get("eval_count", rough_token_count(content))
    return content, input_tok, output_tok


async def _close_sdk_client(client: Any) -> None:
    """Close an AsyncAnthropic / AsyncOpenAI client cleanly without failing
    lightweight test doubles that omit `.close()`."""
    close_fn = getattr(client, "close", None)
    if callable(close_fn):
        res = close_fn()
        if hasattr(res, "__await__"):
            await res


async def _call_anthropic(model_id: str, system: str, user: str, history: list[dict], max_tokens: int) -> tuple[str, int, int]:
    import anthropic
    messages = list(history) + [{"role": "user", "content": user}]
    client = anthropic.AsyncAnthropic(
        api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        timeout=_cloud_timeout(),
    )
    try:
        resp = await client.messages.create(
            model      = model_id,
            max_tokens = max_tokens,
            system     = system or anthropic.NOT_GIVEN,
            messages   = messages,
        )
    finally:
        await _close_sdk_client(client)
    # Claude 5.x models think before answering, so the first block can be a
    # thinking block with no text; join the text blocks instead.
    content    = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")
    input_tok  = resp.usage.input_tokens
    output_tok = resp.usage.output_tokens
    return content, input_tok, output_tok


async def _call_openai(model_id: str, system: str, user: str, history: list[dict], max_tokens: int) -> tuple[str, int, int]:
    from openai import AsyncOpenAI
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.extend(history)
    messages.append({"role": "user", "content": user})
    client = AsyncOpenAI(
        api_key=os.getenv("OPENAI_API_KEY", ""),
        timeout=_cloud_timeout(),
    )
    try:
        resp = await client.chat.completions.create(
            model      = model_id,
            messages   = messages,
            **token_limit(model_id, max_tokens),
        )
    finally:
        await _close_sdk_client(client)
    content    = resp.choices[0].message.content or ""
    input_tok  = resp.usage.prompt_tokens
    output_tok = resp.usage.completion_tokens
    return content, input_tok, output_tok


GOOGLE_OPENAI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai/"


async def _call_google(model_id: str, system: str, user: str, history: list[dict], max_tokens: int) -> tuple[str, int, int]:
    # Route Gemini through its OpenAI-compatible endpoint. The native
    # google.generativeai package is end-of-life; this uses the openai client
    # we already depend on and works with current Gemini 2.5 / 3.x models.
    from openai import AsyncOpenAI
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.extend(history)
    messages.append({"role": "user", "content": user})
    client = AsyncOpenAI(
        api_key  = os.getenv("GOOGLE_API_KEY", ""),
        base_url = os.getenv("GOOGLE_OPENAI_BASE", GOOGLE_OPENAI_BASE),
        timeout  = _cloud_timeout(),
    )
    try:
        resp = await client.chat.completions.create(
            model      = model_id,
            messages   = messages,
            max_tokens = max_tokens,
        )
    finally:
        await _close_sdk_client(client)
    content    = resp.choices[0].message.content or ""
    input_tok  = resp.usage.prompt_tokens
    output_tok = resp.usage.completion_tokens
    return content, input_tok, output_tok


async def _call_deepseek(model_id: str, system: str, user: str, history: list[dict], max_tokens: int) -> tuple[str, int, int]:
    from openai import AsyncOpenAI
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.extend(history)
    messages.append({"role": "user", "content": user})
    client = AsyncOpenAI(
        api_key  = os.getenv("DEEPSEEK_API_KEY", ""),
        base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
        timeout  = _cloud_timeout(),
    )
    try:
        resp = await client.chat.completions.create(
            model      = model_id,
            messages   = messages,
            max_tokens = max_tokens,
        )
    finally:
        await _close_sdk_client(client)
    content    = resp.choices[0].message.content or ""
    input_tok  = resp.usage.prompt_tokens
    output_tok = resp.usage.completion_tokens
    return content, input_tok, output_tok


# ─────────────────────────────────────────────────────────────────────────────
# Main entry point
# ─────────────────────────────────────────────────────────────────────────────

def _guard_note_call(provider: str, model_key: str) -> None:
    """Tell the Guard which provider is about to see this request's context
    (constitution rule data.vault-work-notes logs vault work notes sent to a
    cloud model). Never blocks the call."""
    try:
        from .guard import on_model_call
        on_model_call(provider, model_key)
    except Exception:
        pass


async def call_model(
    user_message:    str,
    system_prompt:   str = "",
    history:         list[dict] | None = None,
    force_model_key: str | None = None,
    force_task_type: str | None = None,
    max_tier:        int = 3,
) -> LLMResponse:
    """
    Call the optimal model for this task and return a standardised LLMResponse.

    Args:
        user_message:    The query / instruction.
        system_prompt:   Optional system context.
        history:         Prior conversation turns [{role, content}].
        force_model_key: Pin to a specific model key from llm_registry.
        force_task_type: Override auto-detected task classification.
        max_tier:        Cap tier (0=local, 1=budget, 2=mid, 3=all).
    """
    history = history or []
    opt = pick_model(
        query           = user_message,
        system_prompt   = system_prompt,
        force_model_key = force_model_key,
        force_task_type = force_task_type,
        max_tier        = max_tier,
    )
    spec  = opt.model
    t0    = time.monotonic()
    error = None
    _guard_note_call(spec.provider, opt.model_key)

    try:
        provider_fn = {
            "ollama":    _call_ollama,
            "anthropic": _call_anthropic,
            "openai":    _call_openai,
            "google":    _call_google,
            "deepseek":  _call_deepseek,
        }.get(spec.provider)

        if provider_fn is None:
            raise ValueError(f"Unknown provider: {spec.provider}")

        if spec.provider == "ollama":
            content, in_tok, out_tok = await provider_fn(
                spec.model_id, system_prompt, user_message, history
            )
        else:
            content, in_tok, out_tok = await provider_fn(
                spec.model_id, system_prompt, user_message, history, spec.max_output
            )

    except Exception as exc:
        content  = f"[{spec.provider}/{spec.model_id} error: {exc}]"
        in_tok   = opt.input_tokens
        out_tok  = 0
        error    = str(exc)

    latency_ms = int((time.monotonic() - t0) * 1000)
    cost_usd   = spec.estimated_cost_usd(in_tok, out_tok)

    return LLMResponse(
        content      = content,
        model_key    = opt.model_key,
        model_label  = spec.label,
        provider     = spec.provider,
        input_tokens = in_tok,
        output_tokens= out_tok,
        cost_usd     = cost_usd,
        latency_ms   = latency_ms,
        task_type    = opt.task_type,
        error        = error,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Streaming entry point
# ─────────────────────────────────────────────────────────────────────────────

async def stream_model(
    user_message:  str,
    system_prompt: str = "",
    history:       list[dict] | None = None,
    model_key:     str | None = None,
) -> AsyncGenerator[str, None]:
    """
    Yield string chunks (tokens) from a provider as they arrive.

    Uses streaming APIs where available:
      • Ollama    — native streaming (/api/chat stream=True)
      • Anthropic — stream_message()
      • OpenAI    — stream=True
      • DeepSeek  — stream=True (OpenAI-compat)
      • Google    — stream=True (OpenAI-compat)

    Raises on connection or auth errors so fallback_chain can catch them.
    """
    history   = history or []
    opt       = pick_model(user_message, system_prompt, force_model_key=model_key)
    spec      = opt.model
    _guard_note_call(spec.provider, opt.model_key)

    if spec.provider == "ollama":
        async for chunk in _stream_ollama(spec.model_id, system_prompt, user_message, history):
            yield chunk

    elif spec.provider == "anthropic":
        async for chunk in _stream_anthropic(spec.model_id, system_prompt, user_message, history, spec.max_output):
            yield chunk

    elif spec.provider in ("openai", "deepseek", "google"):
        async for chunk in _stream_openai_compat(spec, system_prompt, user_message, history):
            yield chunk

    else:
        # Fallback: non-streaming call, emit as single chunk
        resp = await call_model(user_message, system_prompt, history, force_model_key=model_key)
        yield resp.content


# ── Per-provider streaming helpers ───────────────────────────────────────────

async def _stream_ollama(model_id: str, system: str, user: str, history: list[dict]) -> AsyncGenerator[str, None]:
    base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.extend(history)
    messages.append({"role": "user", "content": user})

    import json
    think = _ollama_think()
    async with httpx.AsyncClient() as client:
        for attempt_think in ([think, None] if think is not None else [None]):
            async with client.stream(
                "POST",
                f"{base}/api/chat",
                json=_ollama_payload(model_id, messages, True, attempt_think),
                timeout=_ollama_timeout(),
            ) as resp:
                if attempt_think is not None and resp.status_code == 400:
                    await resp.aread()
                    if _rejects_think(resp):
                        continue          # retry once without the think field
                resp.raise_for_status()
                # Reasoning written inline as <think>...</think> is held back,
                # so only the answer reaches the listener.
                in_reasoning = None       # unknown until the first text arrives
                held = ""
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    chunk = data.get("message", {}).get("content", "")
                    if chunk:
                        if in_reasoning is None:
                            held += chunk
                            stripped = held.lstrip()
                            if not stripped:
                                pass
                            elif stripped.startswith("<think>"):
                                in_reasoning = True
                            elif "<think>".startswith(stripped):
                                pass      # could still become <think>; wait
                            else:
                                in_reasoning = False
                                yield held
                                held = ""
                        elif in_reasoning:
                            held += chunk
                        else:
                            yield chunk
                        if in_reasoning and _THINK_CLOSE in held:
                            rest = held.rsplit(_THINK_CLOSE, 1)[1].lstrip()
                            in_reasoning = False
                            held = ""
                            if rest:
                                yield rest
                    if data.get("done"):
                        break
                if held and in_reasoning is None:
                    yield held
            return


async def _stream_anthropic(model_id: str, system: str, user: str, history: list[dict], max_tokens: int) -> AsyncGenerator[str, None]:
    import anthropic
    messages = list(history) + [{"role": "user", "content": user}]
    client = anthropic.AsyncAnthropic(
        api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        timeout=_cloud_timeout(),
    )
    try:
        async with client.messages.stream(
            model      = model_id,
            max_tokens = max_tokens,
            system     = system or anthropic.NOT_GIVEN,
            messages   = messages,
        ) as stream:
            async for text in stream.text_stream:
                yield text
    finally:
        await _close_sdk_client(client)


async def _stream_openai_compat(spec: "ModelSpec", system: str, user: str, history: list[dict]) -> AsyncGenerator[str, None]:
    from openai import AsyncOpenAI
    if spec.provider == "deepseek":
        client_kwargs: dict[str, Any] = {
            "api_key":  os.getenv("DEEPSEEK_API_KEY", ""),
            "base_url": os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
            "timeout":  _cloud_timeout(),
        }
    elif spec.provider == "google":
        client_kwargs = {
            "api_key":  os.getenv("GOOGLE_API_KEY", ""),
            "base_url": os.getenv("GOOGLE_OPENAI_BASE", GOOGLE_OPENAI_BASE),
            "timeout":  _cloud_timeout(),
        }
    else:
        client_kwargs = {
            "api_key": os.getenv("OPENAI_API_KEY", ""),
            "timeout": _cloud_timeout(),
        }

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.extend(history)
    messages.append({"role": "user", "content": user})

    client = AsyncOpenAI(**client_kwargs)
    try:
        stream = await client.chat.completions.create(
            model      = spec.model_id,
            messages   = messages,
            max_tokens = spec.max_output,
            stream     = True,
        )
        async for chunk in stream:
            delta = chunk.choices[0].delta.content if chunk.choices else None
            if delta:
                yield delta
    finally:
        await _close_sdk_client(client)

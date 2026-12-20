"""
Provider Fallback Chain
=======================
Wraps call_model() with automatic retry logic and monthly budget enforcement.

On any provider error (rate-limit 429, server error 5xx, timeout, auth failure),
the chain marks that provider as temporarily unavailable and immediately retries
with the next cheapest capable model from a higher tier.

Failure tracking is persisted to disk so cooldowns survive server restarts.

Usage:
    from .fallback_chain import call_with_fallback

    response = await call_with_fallback(
        user_message="...",
        system_prompt="...",
        max_retries=4,
    )
"""

from __future__ import annotations

import asyncio
import json as _json
import logging
import os as _os
import time
from pathlib import Path as _Path
from typing import AsyncGenerator

from .cost_tracker import budget_status
from .llm_registry import MODELS, available_models, local_only
from .multi_llm import LLMResponse, call_model
from .token_optimizer import pick_model, classify_task, rough_token_count

logger = logging.getLogger(__name__)

_FAILURE_COOLDOWN: float = float(_os.getenv("PROVIDER_FAILURE_COOLDOWN", "120"))
_COOLDOWN_PATH = _Path(_os.getenv(
    "PROVIDER_COOLDOWN_PATH",
    str(_Path(__file__).parent.parent / "logs" / "provider_cooldowns.json"),
))


class BudgetExceededError(RuntimeError):
    """Raised when `spend.monthly-cap` is reached and local fallback is disabled."""


def _budget_capped() -> tuple[bool, dict]:
    """Return `(is_stopped, status_dict)` from `cost_tracker.budget_status()`."""
    try:
        st = budget_status()
        return bool(st.get("enabled")) and st.get("level") == "stop", st
    except Exception:
        return False, {}


def _budget_strict_raise() -> bool:
    """When `BUDGET_STRICT=1`, raise `BudgetExceededError` instead of falling back to local Ollama."""
    return _os.getenv("BUDGET_STRICT", "0").strip().lower() in ("1", "true", "yes", "on")


def _load_cooldowns() -> dict[str, float]:
    try:
        if _COOLDOWN_PATH.exists():
            with _COOLDOWN_PATH.open("r", encoding="utf-8") as fh:
                data = _json.load(fh)
            now = time.time()
            return {p: u for p, u in data.items() if u > now}
    except Exception:
        pass
    return {}


def _save_cooldowns() -> None:
    try:
        _COOLDOWN_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _COOLDOWN_PATH.open("w", encoding="utf-8") as fh:
            _json.dump(_FAILED_PROVIDERS, fh)
    except Exception:
        pass


_FAILED_PROVIDERS: dict[str, float] = _load_cooldowns()


def _is_retryable(exc: Exception) -> bool:
    """
    True if the error means 'try a different provider'.

    Covers transient errors (rate limits, 5xx, timeouts) AND account-level
    failures (insufficient balance, billing, expired key) — in all these cases
    the same request will succeed on a different provider, so we fall through.
    """
    msg = str(exc).lower()
    return any(k in msg for k in [
        "429", "rate limit", "quota", "overloaded",
        "500", "502", "503", "504", "timeout", "connection",
        "service unavailable", "internal server error",
        # Account / billing failures — skip this provider, try the next
        "402", "insufficient balance", "insufficient_quota",
        "billing", "payment", "exceeded your current quota",
        # Bad / expired key — skip this provider
        "401", "403", "invalid api key", "authentication",
        # Model not available on this backend (e.g. not pulled in Ollama)
        "404", "not found", "model not found",
    ])


def _mark_failed(provider: str) -> None:
    _FAILED_PROVIDERS[provider] = time.time() + _FAILURE_COOLDOWN
    _save_cooldowns()
    logger.warning(f"[fallback] Provider '{provider}' marked unavailable for {_FAILURE_COOLDOWN}s")


def _is_available(provider: str) -> bool:
    until = _FAILED_PROVIDERS.get(provider, 0)
    if time.time() > until:
        if provider in _FAILED_PROVIDERS:
            _FAILED_PROVIDERS.pop(provider, None)
            _save_cooldowns()
        return True
    return False


def _candidate_models(
    query: str,
    system_prompt: str,
    exclude_providers: set[str],
    max_tier: int = 3,
    force_task_type: str | None = None,
) -> list[str]:
    """
    Return model keys ordered by ascending cost, excluding failed providers
    and any providers in exclude_providers. When monthly budget cap is reached,
    only local/free models (`provider == 'ollama'` or zero cost) are offered.
    """
    input_tokens = rough_token_count(query + system_prompt)
    task_type    = force_task_type or classify_task(query, input_tokens)
    capped, _    = _budget_capped()

    candidates = []
    for key, spec in available_models().items():
        if spec.provider in exclude_providers:
            continue
        if not _is_available(spec.provider):
            continue
        cost = spec.estimated_cost_usd(input_tokens, 600)
        if capped and spec.provider != "ollama" and cost > 0:
            continue
        if spec.tier > max_tier:
            continue
        if not spec.can_handle(input_tokens):
            continue
        if task_type not in spec.capabilities:
            continue
        candidates.append((key, cost))

    candidates.sort(key=lambda x: x[1])
    return [k for k, _ in candidates]


def _resolve_effective_model_key(
    user_message: str,
    system_prompt: str,
    force_model_key: str | None,
    force_task_type: str | None = None,
    max_tier: int = 3,
) -> tuple[str | None, bool]:
    """Resolve `force_model_key` safely against `MODELS`, `local_only()`, and
    `spend.monthly-cap`.

    Returns `(effective_force_key, redirected_by_budget)`:
      - Unknown `force_model_key` -> ignored (`None`), preventing `KeyError`.
      - When `local_only()` is active and `force_model_key` points to a cloud
        provider -> redirected to `"ollama/llama3"`.
      - When `spend.monthly-cap` is stopped and `force_model_key` points to a
        paid cloud provider -> raises `BudgetExceededError` if `BUDGET_STRICT=1`,
        else redirects to `"ollama/llama3"`.
    """
    capped, st = _budget_capped()
    if not force_model_key:
        if capped and _budget_strict_raise() and not local_only():
            raise BudgetExceededError(
                f"Monthly cloud budget cap reached (${st.get('spent_usd', 0):.2f} / "
                f"${st.get('budget_usd', 0):.2f} for {st.get('month', '')})."
            )
        return None, capped

    spec = MODELS.get(force_model_key)
    if spec is None:
        logger.warning(f"[fallback] Unknown force_model_key '{force_model_key}'; falling back to router.")
        opt = pick_model(
            query=user_message,
            system_prompt=system_prompt,
            force_model_key=None,
            force_task_type=force_task_type,
            max_tier=max_tier,
        )
        force_model_key = opt.model_key
        spec = opt.model

    if local_only() and spec.provider != "ollama":
        return "ollama/llama3", False

    if capped and spec.provider != "ollama" and (spec.cost_input_per_m > 0 or spec.cost_output_per_m > 0):
        if _budget_strict_raise():
            raise BudgetExceededError(
                f"Monthly cloud budget cap reached (${st.get('spent_usd', 0):.2f} / "
                f"${st.get('budget_usd', 0):.2f} for {st.get('month', '')}); "
                f"refusing paid cloud model '{force_model_key}'."
            )
        logger.warning(
            "[fallback] Monthly budget cap reached ($%.2f / $%.2f); redirecting '%s' to local ollama/llama3.",
            st.get("spent_usd", 0.0), st.get("budget_usd", 0.0), force_model_key,
        )
        return "ollama/llama3", True

    return force_model_key, False


async def call_with_fallback(
    user_message:    str,
    system_prompt:   str = "",
    history:         list[dict] | None = None,
    force_model_key: str | None = None,
    force_task_type: str | None = None,
    max_tier:        int = 3,
    max_retries:     int = 4,
    trace:           "object | None" = None,
) -> LLMResponse:
    """
    Call the optimal model with automatic provider fallback and monthly budget cap.

    Tries up to max_retries different models before falling back to local Ollama.
    On retryable error: marks provider failed, tries next cheapest candidate.
    On non-retryable error (e.g. bad request): raises immediately.
    """
    had_force = bool(force_model_key)
    effective_force, budget_redirected = _resolve_effective_model_key(
        user_message,
        system_prompt,
        force_model_key,
        force_task_type=force_task_type,
        max_tier=max_tier,
    )

    if trace is not None and budget_redirected:
        try:
            trace.add_event("budget_cap_local_fallback", requested_model=force_model_key or "auto")
        except Exception:
            pass

    if had_force and effective_force:
        return await call_model(
            user_message    = user_message,
            system_prompt   = system_prompt,
            history         = history,
            force_model_key = effective_force,
            force_task_type = force_task_type,
            max_tier        = max_tier,
        )

    tried_providers: set[str] = set()
    last_exc: Exception | None = None

    for attempt in range(max_retries):
        candidates = _candidate_models(
            user_message,
            system_prompt,
            tried_providers,
            max_tier,
            force_task_type,
        )
        if not candidates:
            break

        model_key = candidates[0]
        spec      = MODELS[model_key]

        logger.info(f"[fallback] Attempt {attempt+1}: {spec.label} ({spec.provider})")

        try:
            response = await call_model(
                user_message    = user_message,
                system_prompt   = system_prompt,
                history         = history,
                force_model_key = model_key,
                force_task_type = force_task_type,
                max_tier        = max_tier,
            )

            if response.error and _is_retryable(Exception(response.error)):
                raise RuntimeError(response.error)

            if attempt > 0:
                logger.info(f"[fallback] Succeeded on attempt {attempt+1} with {spec.label}")

            return response

        except Exception as exc:
            last_exc = exc
            if _is_retryable(exc):
                _mark_failed(spec.provider)
                tried_providers.add(spec.provider)
                logger.warning(f"[fallback] {spec.provider} failed: {exc}. Trying next.")
                if trace is not None:
                    try:
                        trace.add_event("model_fallback", attempt=attempt + 1,
                                        provider=spec.provider, model_key=model_key,
                                        error=str(exc)[:200])
                    except Exception:
                        pass
                await asyncio.sleep(0.5 * (attempt + 1))   # brief back-off
            else:
                # Non-retryable (malformed request) — fail fast
                raise

    # Degraded last resort (or budget-capped route): force the local Ollama model
    # regardless of tier or capability filters. Free and always available if Ollama is up.
    if budget_redirected:
        logger.warning("[fallback] Monthly budget cap active; routing to local ollama/llama3.")
    else:
        logger.warning("[fallback] All cloud candidates failed; trying local ollama/llama3 as last resort.")
    try:
        return await call_model(
            user_message    = user_message,
            system_prompt   = system_prompt,
            history         = history,
            force_model_key = "ollama/llama3",
            force_task_type = force_task_type,
        )
    except Exception as exc:
        last_exc = exc

    logger.error(f"[fallback] All providers exhausted, including local. Last error: {last_exc}")
    return LLMResponse(
        content       = (
            "[No model could be reached. Cloud providers failed "
            f"({last_exc}); local Ollama is also unavailable. "
            "Check your API keys/balance in .env, or confirm Ollama is running "
            "with `ollama list`.]"
        ),
        model_key     = "none",
        model_label   = "None",
        provider      = "none",
        input_tokens  = 0,
        output_tokens = 0,
        cost_usd      = 0.0,
        latency_ms    = 0,
        task_type     = "unknown",
        error         = str(last_exc),
    )


# ── Streaming variant ──────────────────────────────────────────────────────

async def stream_with_fallback(
    user_message:    str,
    system_prompt:   str = "",
    history:         list[dict] | None = None,
    force_model_key: str | None = None,
    force_task_type: str | None = None,
    max_tier:        int = 3,
) -> AsyncGenerator[dict, None]:
    """
    Streaming version. Yields dicts:
      {"token": "...", "done": False, "model_key": "..."}
      {"token": "",    "done": True,  "model_key": "...", "cost_usd": ..., "provider": ...}

    Important invariants:
      1. Resolves `force_model_key` through `_resolve_effective_model_key` so
         `local_only()`, `spend.monthly-cap`, and unknown model keys emit the
         actual executed `model_key`, `provider`, and `cost_usd=0.0` (never KeyError).
      2. Prevents mid-stream retry concatenation corruption: once ANY token has
         been yielded to the caller, an exception aborts cleanly with `done: True`
         and an `error` field rather than retrying another provider and concatenating
         a brand-new response onto the partial output.
    """
    from .multi_llm import stream_model

    had_force = bool(force_model_key)
    effective_force, _budget_redirected = _resolve_effective_model_key(
        user_message,
        system_prompt,
        force_model_key,
        force_task_type=force_task_type,
        max_tier=max_tier,
    )

    tried_providers: set[str] = set()
    max_attempts = 1 if (had_force and effective_force) else 4

    for attempt in range(max_attempts):
        candidates = (
            [effective_force]
            if (had_force and effective_force)
            else _candidate_models(
                user_message,
                system_prompt,
                tried_providers,
                max_tier,
                force_task_type,
            )
        )

        if not candidates:
            break

        requested_key = candidates[0]
        # Resolve through pick_model so the emitted metadata ALWAYS matches the
        # actual model/provider executed by stream_model() (e.g. under local_only()).
        opt = pick_model(
            query           = user_message,
            system_prompt   = system_prompt,
            force_model_key = requested_key,
            force_task_type = force_task_type,
            max_tier        = max_tier,
        )
        executed_key = opt.model_key
        spec         = opt.model
        yielded_any  = False
        full_content = ""

        try:
            async for chunk in stream_model(
                user_message  = user_message,
                system_prompt = system_prompt,
                history       = history or [],
                model_key     = executed_key,
            ):
                if chunk:
                    yielded_any = True
                    full_content += chunk
                    yield {"token": chunk, "done": False, "model_key": executed_key}

            out_tok = rough_token_count(full_content) if full_content else 0
            in_tok  = rough_token_count(user_message + system_prompt)

            yield {
                "token":         "",
                "done":          True,
                "model_key":     executed_key,
                "model_label":   spec.label,
                "provider":      spec.provider,
                "cost_usd":      spec.estimated_cost_usd(in_tok, out_tok),
                "input_tokens":  in_tok,
                "output_tokens": out_tok,
                "task_type":     opt.task_type,
            }
            return

        except Exception as exc:
            if yielded_any:
                # Never retry mid-stream after tokens have already reached the client!
                logger.warning(
                    "[fallback] Stream interrupted mid-response on %s/%s after %d chars: %s",
                    spec.provider, spec.model_id, len(full_content), exc,
                )
                out_tok = rough_token_count(full_content)
                in_tok  = rough_token_count(user_message + system_prompt)
                yield {
                    "token":         "",
                    "done":          True,
                    "model_key":     executed_key,
                    "model_label":   spec.label,
                    "provider":      spec.provider,
                    "cost_usd":      spec.estimated_cost_usd(in_tok, out_tok),
                    "input_tokens":  in_tok,
                    "output_tokens": out_tok,
                    "task_type":     opt.task_type,
                    "error":         f"Stream interrupted: {exc}",
                    "interrupted":   True,
                }
                return

            if not (had_force and effective_force) and _is_retryable(exc):
                _mark_failed(spec.provider)
                tried_providers.add(spec.provider)
                await asyncio.sleep(0.3)
            else:
                yield {
                    "token":       f"[{spec.provider}/{spec.model_id} error: {exc}]",
                    "done":        True,
                    "model_key":   executed_key,
                    "model_label": spec.label,
                    "provider":    spec.provider,
                    "cost_usd":    0.0,
                    "error":       str(exc),
                }
                return

    # Degraded last resort: stream from local Ollama regardless of filters.
    local_spec = MODELS["ollama/llama3"]
    yielded_local = False
    full = ""
    try:
        async for chunk in stream_model(
            user_message  = user_message,
            system_prompt = system_prompt,
            history       = history or [],
            model_key     = "ollama/llama3",
        ):
            if chunk:
                yielded_local = True
                full += chunk
                yield {"token": chunk, "done": False, "model_key": "ollama/llama3"}
        yield {
            "token":         "",
            "done":          True,
            "model_key":     "ollama/llama3",
            "model_label":   local_spec.label,
            "provider":      "ollama",
            "cost_usd":      0.0,
            "input_tokens":  rough_token_count(user_message + system_prompt),
            "output_tokens": rough_token_count(full) if full else 0,
            "task_type":     force_task_type or classify_task(user_message),
        }
        return
    except Exception as exc:
        if yielded_local:
            yield {
                "token":         "",
                "done":          True,
                "model_key":     "ollama/llama3",
                "model_label":   local_spec.label,
                "provider":      "ollama",
                "cost_usd":      0.0,
                "input_tokens":  rough_token_count(user_message + system_prompt),
                "output_tokens": rough_token_count(full),
                "error":         f"Stream interrupted: {exc}",
                "interrupted":   True,
            }
            return
        yield {
            "token": (
                "[No model could be reached. Cloud providers failed and local "
                f"Ollama is also unavailable ({exc}). Check API keys/balance in "
                ".env, or run `ollama list` to confirm llama3 is pulled.]"
            ),
            "done": True, "model_key": "none", "provider": "none", "cost_usd": 0.0,
            "error": str(exc),
        }

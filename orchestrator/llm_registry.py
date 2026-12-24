"""
LLM Registry — complete catalog of available models.

Each model entry defines:
  • provider          : API backend to call
  • model_id          : exact model string for the API
  • tier              : 0 (local/free) → 3 (premium)
  • cost_input_per_m  : USD per 1M input tokens
  • cost_output_per_m : USD per 1M output tokens
  • context_window    : max input tokens
  • max_output        : max response tokens
  • capabilities      : set of task tags this model handles well
  • requires_env      : env var that must be non-empty for this model to be available

Task tags (used by the optimizer):
  classification  — intent detection, routing decisions, yes/no
  retrieval       — summarising retrieved chunks
  summary         — condensing long text
  advisory        — strategic, consultative, business writing
  reasoning       — multi-step logic, analysis, synthesis
  code            — generating or reviewing code
  creative        — proposals, articles, LinkedIn posts
  long_context    — processing docs > 32k tokens
  fast            — latency-sensitive, needs quick response
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from dotenv import load_dotenv

load_dotenv()

Provider = Literal["ollama", "openai", "anthropic", "google", "deepseek"]

ALL_TASK_TAGS = {
    "classification", "retrieval", "summary", "advisory",
    "reasoning", "code", "creative", "long_context", "fast",
}


@dataclass
class ModelSpec:
    model_id:           str
    provider:           Provider
    tier:               int                        # 0 = free/local, 1 = budget, 2 = mid, 3 = premium
    label:              str                        # human-readable name
    cost_input_per_m:   float                      # USD per 1M input tokens
    cost_output_per_m:  float                      # USD per 1M output tokens
    context_window:     int                        # max input tokens
    max_output:         int                        # max generation tokens
    capabilities:       set[str] = field(default_factory=set)
    requires_env:       str | None = None          # env var key that must be set
    supports_tools:     bool = True                # reliable function/tool calling
    deprecated:         bool = False               # true for legacy aliases / retiring models
    replacement_key:    str | None = None          # recommended successor model key
    # A dated price change, (ISO date, input, output): from that day on the
    # new rates apply. Used for introductory prices with a published end.
    price_after:        tuple[str, float, float] | None = None
    # Prompt-length pricing, (threshold tokens, input, output): a request whose
    # prompt is over the threshold pays these rates for the whole request.
    long_prompt:        tuple[int, float, float] | None = None

    def is_available(self) -> bool:
        if self.requires_env is None:
            return True
        val = os.getenv(self.requires_env, "").strip()
        if not val:
            return False
        # Reject unedited placeholder values from .env.example so a model
        # is not treated as available just because the key var is non-empty.
        low = val.lower()
        if any(m in low for m in ("your_", "_here", "changeme", "replace", "xxxx", "<", "...")):
            return False
        if len(val) < 12:
            return False
        return True

    def rates(self, input_tokens: int = 0, on: "date | None" = None) -> tuple[float, float]:
        """USD per 1M (input, output) tokens for a request of this size today."""
        cin, cout = self.cost_input_per_m, self.cost_output_per_m
        if self.price_after:
            day = (on or date.today()).isoformat()
            if day >= self.price_after[0]:
                cin, cout = self.price_after[1], self.price_after[2]
        if self.long_prompt and input_tokens > self.long_prompt[0]:
            cin, cout = self.long_prompt[1], self.long_prompt[2]
        return cin, cout

    def estimated_cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        cin, cout = self.rates(input_tokens)
        return (
            input_tokens  / 1_000_000 * cin +
            output_tokens / 1_000_000 * cout
        )

    def can_handle(self, input_tokens: int) -> bool:
        """True if the input fits within this model's context window."""
        return input_tokens < self.context_window * 0.90   # 10% safety margin


# ─────────────────────────────────────────────────────────────────────────────
# MODEL CATALOG
# ─────────────────────────────────────────────────────────────────────────────
#
# Pricing source: each provider's public pricing page, checked 24 Dec 2026.
# Prices are USD per 1M tokens. Update when providers change rates.
#   Anthropic  platform.claude.com/docs/en/about-claude/pricing
#   Google     ai.google.dev/gemini-api/docs/pricing
#   DeepSeek   api-docs.deepseek.com/quick_start/pricing (peak rates used;
#              off-peak is half: outside 01-04 and 06-10 UTC on weekdays)
#   OpenAI     developers.openai.com/api/docs/pricing (GPT-6 family added 24 Dec
#              2026). GPT-4o and GPT-4o mini shut down on 14 Jan 2027 (OpenAI
#              deprecations page); gpt-4.1 / gpt-4.1-mini are current, while
#              openai/gpt-4o and openai/gpt-4o-mini remain as backwards-compat
#              aliases routed to gpt-4.1 / gpt-4.1-mini.
#
# The local model is configured dynamically from env, not frozen at import time.
# The registry key stays "ollama/llama3" because memory, the fallback chain and
# the cost ledger all refer to it by that name; only the model behind it changes.
#   OLLAMA_MODEL         model tag to run (must be pulled on that machine)
#   OLLAMA_NUM_CTX       context window to request from Ollama
#   OLLAMA_CAPABILITIES  comma list of task tags the local model may take
#   LLM_LOCAL_ONLY       1 = never call a cloud provider (independent mode)

_DEFAULT_LOCAL_CAPS = {"classification", "retrieval", "summary", "fast"}


def local_model_id() -> str:
    """Return the currently configured Ollama model tag from `OLLAMA_MODEL`."""
    return os.getenv("OLLAMA_MODEL", "llama3").strip() or "llama3"


# Module-level compatibility snapshot (updated dynamically via LocalModelSpec).
_LOCAL_MODEL_ID = local_model_id()


def _local_ctx() -> int:
    try:
        return max(2048, int(os.getenv("OLLAMA_NUM_CTX", "8192")))
    except ValueError:
        return 8192


def _local_caps() -> set[str]:
    raw = os.getenv("OLLAMA_CAPABILITIES", "").strip()
    if not raw:
        return set(_DEFAULT_LOCAL_CAPS)
    caps = {c.strip() for c in raw.split(",") if c.strip()} & ALL_TASK_TAGS
    return caps or set(_DEFAULT_LOCAL_CAPS)


class _LocalModelSpec(ModelSpec):
    """Dynamic ModelSpec for `ollama/llama3` that reads `OLLAMA_MODEL`,
    `OLLAMA_NUM_CTX`, and `OLLAMA_CAPABILITIES` from `os.environ` at access
    time, so runtime environment changes take effect without reloading."""

    @property  # type: ignore[override]
    def model_id(self) -> str:
        return local_model_id()

    @model_id.setter
    def model_id(self, value: str) -> None:
        self._static_model_id = value

    @property  # type: ignore[override]
    def label(self) -> str:
        mid = local_model_id()
        return "Llama 3 8B (local)" if mid == "llama3" else f"{mid} (local)"

    @label.setter
    def label(self, value: str) -> None:
        self._static_label = value

    @property  # type: ignore[override]
    def context_window(self) -> int:
        return _local_ctx()

    @context_window.setter
    def context_window(self, value: int) -> None:
        self._static_ctx = value

    @property  # type: ignore[override]
    def capabilities(self) -> set[str]:
        return _local_caps()

    @capabilities.setter
    def capabilities(self, value: set[str]) -> None:
        self._static_caps = value


def local_only() -> bool:
    """True when no cloud provider may be called.

    Either the whole system is in independent mode (LLM_LOCAL_ONLY=1), or the
    current request holds content that must stay on local models: the Guard's
    privacy check (constitution rule data.work-local; Aaron, 13 Dec 2026:
    switch to the local model rather than refuse).
    """
    if os.getenv("LLM_LOCAL_ONLY", "0").strip().lower() in ("1", "true", "yes", "on"):
        return True
    try:
        from .guard import requires_local
        return requires_local()
    except Exception:
        return False


MODELS: dict[str, ModelSpec] = {

    # ── Tier 0 — Local / Free ─────────────────────────────────────────────
    "ollama/llama3": _LocalModelSpec(
        model_id          = _LOCAL_MODEL_ID,
        provider          = "ollama",
        tier              = 0,
        label             = "Llama 3 8B (local)" if _LOCAL_MODEL_ID == "llama3" else f"{_LOCAL_MODEL_ID} (local)",
        cost_input_per_m  = 0.0,
        cost_output_per_m = 0.0,
        context_window    = _local_ctx(),
        max_output        = 2_048,
        capabilities      = _local_caps(),
    ),

    # ── Tier 1 — Budget Cloud ─────────────────────────────────────────────
    "deepseek/deepseek-chat": ModelSpec(
        model_id          = "deepseek-flash",
        provider          = "deepseek",
        tier              = 1,
        label             = "DeepSeek V4.1 Flash",
        cost_input_per_m  = 0.30,
        cost_output_per_m = 1.20,
        context_window    = 1_000_000,
        max_output        = 8_192,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "code", "creative", "fast"},
        requires_env      = "DEEPSEEK_API_KEY",
    ),
    "google/gemini-2.5-flash-lite": ModelSpec(
        model_id          = "gemini-2.5-flash-lite",
        provider          = "google",
        tier              = 1,
        label             = "Gemini 2.5 Flash-Lite",
        cost_input_per_m  = 0.10,
        cost_output_per_m = 0.40,
        context_window    = 1_000_000,
        max_output        = 8_192,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "creative", "reasoning", "long_context", "fast"},
        requires_env      = "GOOGLE_API_KEY",
    ),
    "google/gemini-2.5-flash": ModelSpec(
        model_id          = "gemini-2.5-flash",
        provider          = "google",
        tier              = 1,
        label             = "Gemini 2.5 Flash",
        cost_input_per_m  = 0.30,
        cost_output_per_m = 2.50,
        context_window    = 1_000_000,
        max_output        = 8_192,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context", "fast"},
        requires_env      = "GOOGLE_API_KEY",
    ),
    "anthropic/claude-sonnet-5-6": ModelSpec(
        model_id          = "claude-sonnet-5-6",
        provider          = "anthropic",
        tier              = 2,
        label             = "Claude Sonnet 5.6",
        cost_input_per_m  = 2.00,
        cost_output_per_m = 10.00,
        context_window    = 1_000_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "ANTHROPIC_API_KEY",
    ),
    "google/gemini-3.8-flash": ModelSpec(
        model_id          = "gemini-3.8-flash",
        provider          = "google",
        tier              = 2,
        label             = "Gemini 3.8 Flash",
        cost_input_per_m  = 0.75,
        cost_output_per_m = 3.75,
        price_after       = ("2027-01-01", 1.50, 7.50),
        context_window    = 1_000_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context", "fast"},
        requires_env      = "GOOGLE_API_KEY",
    ),
    "google/gemini-3.5-flash-lite": ModelSpec(
        model_id          = "gemini-3.5-flash-lite",
        provider          = "google",
        tier              = 1,
        label             = "Gemini 3.5 Flash-Lite",
        cost_input_per_m  = 0.30,
        cost_output_per_m = 2.50,
        context_window    = 1_000_000,
        max_output        = 8_192,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "creative", "reasoning", "long_context", "fast"},
        requires_env      = "GOOGLE_API_KEY",
    ),
    "google/gemini-4-neon": ModelSpec(
        model_id          = "gemini-4-neon",
        provider          = "google",
        tier              = 2,
        label             = "Gemini 4 Neon",
        cost_input_per_m  = 3.00,
        cost_output_per_m = 15.00,
        context_window    = 1_000_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "GOOGLE_API_KEY",
    ),
    "openai/gpt-6-luna": ModelSpec(
        model_id          = "gpt-6-luna",
        provider          = "openai",
        tier              = 1,
        label             = "GPT-6 Luna",
        cost_input_per_m  = 0.10,
        cost_output_per_m = 0.50,
        context_window    = 272_000,   # short-rate limit; the page gives no larger window
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "code", "creative", "fast"},
        requires_env      = "OPENAI_API_KEY",
    ),
    "openai/gpt-6-1-terra": ModelSpec(
        model_id          = "gpt-6.1-terra",
        provider          = "openai",
        tier              = 1,
        label             = "GPT-6.1 Terra",
        cost_input_per_m  = 1.00,
        cost_output_per_m = 5.00,
        context_window    = 272_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context", "fast"},
        requires_env      = "OPENAI_API_KEY",
    ),
    "openai/gpt-6-2-sol": ModelSpec(
        model_id          = "gpt-6.2-sol",
        provider          = "openai",
        tier              = 2,
        label             = "GPT-6.2 Sol",
        cost_input_per_m  = 2.00,
        cost_output_per_m = 10.00,
        context_window    = 272_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "OPENAI_API_KEY",
    ),
    "openai/gpt-6-3-astra": ModelSpec(
        model_id          = "gpt-6.3-astra",
        provider          = "openai",
        tier              = 3,
        label             = "GPT-6.3 Astra",
        cost_input_per_m  = 8.00,
        cost_output_per_m = 40.00,
        context_window    = 272_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "OPENAI_API_KEY",
    ),
    "openai/gpt-4.1-mini": ModelSpec(
        model_id          = "gpt-4.1-mini",
        provider          = "openai",
        tier              = 1,
        label             = "GPT-4.1 Mini",
        cost_input_per_m  = 0.40,
        cost_output_per_m = 1.60,
        context_window    = 1_000_000,
        max_output        = 32_768,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "code", "creative", "long_context", "fast"},
        requires_env      = "OPENAI_API_KEY",
    ),
    # Deprecated alias (GPT-4o mini retires 14 Jan 2027); routes to gpt-4.1-mini
    "openai/gpt-4o-mini": ModelSpec(
        model_id          = "gpt-4.1-mini",
        provider          = "openai",
        tier              = 1,
        label             = "GPT-4o Mini (deprecated → GPT-4.1 Mini)",
        cost_input_per_m  = 0.40,
        cost_output_per_m = 1.60,
        context_window    = 128_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "code", "creative", "fast"},
        requires_env      = "OPENAI_API_KEY",
        deprecated        = True,
        replacement_key   = "openai/gpt-4.1-mini",
    ),
    "anthropic/claude-haiku-4-5": ModelSpec(
        model_id          = "claude-haiku-4-5-20251001",
        provider          = "anthropic",
        tier              = 1,
        label             = "Claude Haiku 4.5",
        cost_input_per_m  = 1.00,
        cost_output_per_m = 5.00,
        context_window    = 200_000,
        max_output        = 8_192,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "creative", "fast", "long_context"},
        requires_env      = "ANTHROPIC_API_KEY",
    ),
    "anthropic/claude-haiku-5-5": ModelSpec(
        model_id          = "claude-haiku-5-5",
        provider          = "anthropic",
        tier              = 1,
        label             = "Claude Haiku 5.5",
        cost_input_per_m  = 0.10,
        cost_output_per_m = 0.50,
        long_prompt       = (100_000, 0.50, 2.50),
        context_window    = 1_000_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "creative", "code", "fast", "long_context"},
        requires_env      = "ANTHROPIC_API_KEY",
    ),

    # ── Tier 2 — Mid ─────────────────────────────────────────────────────
    # Introductory price to 31 Dec 2026, then the standard rate.
    "google/gemini-3.7-flash": ModelSpec(
        model_id          = "gemini-3.7-flash",
        provider          = "google",
        tier              = 2,
        label             = "Gemini 3.7 Flash",
        cost_input_per_m  = 0.75,
        cost_output_per_m = 3.75,
        price_after       = ("2027-01-01", 1.50, 7.50),
        context_window    = 1_000_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context", "fast"},
        requires_env      = "GOOGLE_API_KEY",
        deprecated        = True,
        replacement_key   = "google/gemini-3.8-flash",
    ),
    "anthropic/claude-sonnet-5-5": ModelSpec(
        model_id          = "claude-sonnet-5-5",
        provider          = "anthropic",
        tier              = 2,
        label             = "Claude Sonnet 5.5",
        cost_input_per_m  = 2.00,
        cost_output_per_m = 10.00,
        context_window    = 1_000_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "ANTHROPIC_API_KEY",
        deprecated        = True,
        replacement_key   = "anthropic/claude-sonnet-5-6",
    ),
    "deepseek/deepseek-reasoner": ModelSpec(
        model_id          = "deepseek-v4-pro",
        provider          = "deepseek",
        tier              = 2,
        label             = "DeepSeek V4 Pro",
        cost_input_per_m  = 1.32,
        cost_output_per_m = 3.96,
        context_window    = 1_000_000,
        max_output        = 32_768,
        capabilities      = {"reasoning", "code", "advisory", "summary", "classification"},
        requires_env      = "DEEPSEEK_API_KEY",
        supports_tools    = True,   # deepseek-v4-pro supports function calling
    ),
    "google/gemini-2.5-pro": ModelSpec(
        model_id          = "gemini-2.5-pro",
        provider          = "google",
        tier              = 2,
        label             = "Gemini 2.5 Pro",
        cost_input_per_m  = 1.25,
        cost_output_per_m = 10.00,
        context_window    = 1_000_000,
        max_output        = 8_192,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "GOOGLE_API_KEY",
    ),
    "anthropic/claude-sonnet-4-6": ModelSpec(
        model_id          = "claude-sonnet-4-6",
        provider          = "anthropic",
        tier              = 2,
        label             = "Claude Sonnet 4.6",
        cost_input_per_m  = 3.00,
        cost_output_per_m = 15.00,
        context_window    = 200_000,
        max_output        = 8_192,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "ANTHROPIC_API_KEY",
    ),
    "openai/gpt-4.1": ModelSpec(
        model_id          = "gpt-4.1",
        provider          = "openai",
        tier              = 2,
        label             = "GPT-4.1",
        cost_input_per_m  = 2.00,
        cost_output_per_m = 8.00,
        context_window    = 1_000_000,
        max_output        = 32_768,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "OPENAI_API_KEY",
    ),
    # Deprecated alias (GPT-4o retires 14 Jan 2027); routes to gpt-4.1
    "openai/gpt-4o": ModelSpec(
        model_id          = "gpt-4.1",
        provider          = "openai",
        tier              = 2,
        label             = "GPT-4o (deprecated → GPT-4.1)",
        cost_input_per_m  = 2.00,
        cost_output_per_m = 8.00,
        context_window    = 128_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "OPENAI_API_KEY",
        deprecated        = True,
        replacement_key   = "openai/gpt-4.1",
    ),

    # ── Tier 3 — Premium ─────────────────────────────────────────────────
    "anthropic/claude-opus-5-5": ModelSpec(
        model_id          = "claude-opus-5-5",
        provider          = "anthropic",
        tier              = 3,
        label             = "Claude Opus 5.5",
        cost_input_per_m  = 4.00,
        cost_output_per_m = 20.00,
        context_window    = 1_000_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "ANTHROPIC_API_KEY",
        deprecated        = True,
        replacement_key   = "anthropic/claude-opus-5-6",
    ),
    "anthropic/claude-opus-5-6": ModelSpec(
        model_id          = "claude-opus-5-6",
        provider          = "anthropic",
        tier              = 3,
        label             = "Claude Opus 5.6",
        cost_input_per_m  = 4.00,
        cost_output_per_m = 20.00,
        context_window    = 1_000_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "ANTHROPIC_API_KEY",
    ),
    "anthropic/claude-opus-4-8": ModelSpec(
        model_id          = "claude-opus-4-8",
        provider          = "anthropic",
        tier              = 3,
        label             = "Claude Opus 4.8",
        cost_input_per_m  = 5.00,
        cost_output_per_m = 25.00,
        context_window    = 200_000,
        max_output        = 8_192,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "ANTHROPIC_API_KEY",
    ),
    "anthropic/claude-fable-5": ModelSpec(
        model_id          = "claude-fable-5-2",
        provider          = "anthropic",
        tier              = 3,
        label             = "Claude Fable 5.2",
        cost_input_per_m  = 8.00,
        cost_output_per_m = 40.00,
        context_window    = 1_000_000,
        max_output        = 16_384,
        capabilities      = {"classification", "retrieval", "summary", "advisory", "reasoning", "code", "creative", "long_context"},
        requires_env      = "ANTHROPIC_API_KEY",
    ),
}


def available_models() -> dict[str, ModelSpec]:
    """Return only non-deprecated models whose required env var is set.

    In independent mode (LLM_LOCAL_ONLY=1) only local models are offered, so
    nothing downstream can select a cloud provider.
    """
    if local_only():
        return {k: v for k, v in MODELS.items() if v.provider == "ollama" and not v.deprecated}
    return {k: v for k, v in MODELS.items() if v.is_available() and not v.deprecated}


def models_by_tier(max_tier: int = 3) -> dict[str, ModelSpec]:
    """Return available models up to and including max_tier."""
    return {k: v for k, v in available_models().items() if v.tier <= max_tier}

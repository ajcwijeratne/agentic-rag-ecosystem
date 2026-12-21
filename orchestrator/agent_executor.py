"""Agentic Tool-Calling Executor facade.

Domain logic lives under `orchestrator.executor_pkg`:
  - `tools.py`: local Command Centre tool specs, n8n discovery, Guard-checked execution
  - `loops.py`: OpenAI-compatible and Anthropic tool-calling provider loops
  - `runner.py`: tool model selection and Guard-reviewed `run_agentic_turn` stream

This module preserves all public, Constitution-enforced, and test-monkeypatched symbols.
"""

from __future__ import annotations

import os

from .context_hygiene import compact_messages, redact_secrets
from .cost_tracker import tracker as cost_tracker
from .executor_pkg.loops import (
    _anthropic_loop,
    _chunk_text,
    _openai_loop,
    _tool_call_for_history,
)
from .executor_pkg.runner import (
    _agentic_turn,
    _eligible_tool_models,
    _is_effective_action_tool,
    _pick_tool_model,
    _tool_ran,
    run_agentic_turn as _run_agentic_turn,
)
from .executor_pkg.tools import (
    MAX_TOOL_ITERS,
    _AUTONOMOUS_GUIDANCE,
    _LOCAL_TOOL_NAMES as _PKG_LOCAL_TOOL_NAMES,
    _LOCAL_TOOLS,
    _TOOL_USE_GUIDANCE,
    _TOOLS_CACHE,
    _TOOLS_TTL,
    _anthropic_tools,
    _execute as _pkg_execute,
    _execute_local_tool as _pkg_execute_local_tool,
    _openai_tools,
    _sanitize,
    get_available_tools,
    get_n8n_tools,
)
from .llm_registry import MODELS
from .token_optimizer import pick_model, rough_token_count

# Refresh env-sensitive tier floor & clear tool cache when importlib.reload(agent_executor) runs.
_MIN_TOOL_TIER = int(os.getenv("MIN_TOOL_TIER", "1"))
_TOOLS_CACHE.update({"tools": None, "fetched_at": 0.0})
_LOCAL_TOOL_NAMES = set(_PKG_LOCAL_TOOL_NAMES)

# Top-level bindings preserved for AST inspection by constitution/rules.yaml tests.
_execute = _pkg_execute
_execute_local_tool = _pkg_execute_local_tool
run_agentic_turn = _run_agentic_turn

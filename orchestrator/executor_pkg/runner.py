"""Model selection and Guard-reviewed agentic turn runner."""

from __future__ import annotations

import logging
import os
from typing import AsyncGenerator

from .tools import _AUTONOMOUS_GUIDANCE, _TOOL_USE_GUIDANCE, _facade, _sanitize

logger = logging.getLogger(__name__)

_MIN_TOOL_TIER = int(os.getenv("MIN_TOOL_TIER", "1"))


def _eligible_tool_models(max_tier: int):
    """Funded, cloud, function-calling-capable models within max_tier."""
    from ..llm_registry import available_models

    return {
        k: v
        for k, v in available_models().items()
        if v.provider != "ollama" and getattr(v, "supports_tools", True) and v.tier <= max_tier
    }


def _pick_tool_model(
    query: str,
    system_prompt: str,
    max_tier: int,
    force_model_key: str | None = None,
) -> str:
    """Choose the model for a tool (agentic) turn."""
    ae = _facade()
    eligible = ae._eligible_tool_models(max_tier)

    override = (force_model_key or os.getenv("TOOL_MODEL_KEY", "").strip()) or None
    if override and override in eligible:
        return override
    if override and override in ae.MODELS and not getattr(ae.MODELS[override], "supports_tools", True):
        logger.debug("Requested model %s does not support tools; falling back to policy default", override)

    from .. import model_policy

    draft_key = model_policy.model_for("draft")
    if draft_key and draft_key in eligible:
        return draft_key

    if not eligible:
        return ae.pick_model(query, system_prompt, max_tier=max(1, max_tier)).model_key

    floor = max(ae._MIN_TOOL_TIER, min(v.tier for v in eligible.values()))
    tiers_at_or_above = sorted({v.tier for v in eligible.values() if v.tier >= floor})
    target_tier = tiers_at_or_above[0] if tiers_at_or_above else min(v.tier for v in eligible.values())

    in_tier = [(k, v) for k, v in eligible.items() if v.tier == target_tier]
    in_tier.sort(key=lambda kv: (
        0 if "code" in kv[1].capabilities else 1,
        -len(kv[1].capabilities),
        -kv[1].cost_input_per_m,
        kv[0],
    ))
    return in_tier[0][0]


def _tool_ran(result: str) -> bool:
    """True when a tool result means the tool actually did its work."""
    return not any(m in (result or "") for m in ("[tool error", "[gated", "[refused", "[waiting for Aaron"))


def _is_effective_action_tool(tool_name: str) -> bool:
    """True if tool executes a real state-mutating action rather than read/search/draft/propose."""
    if not tool_name:
        return False
    name = tool_name.lower().strip()
    if name.startswith(("get_", "list_", "search_", "read_", "retrieve_", "fetch_", "find_", "check_", "inspect_")):
        return False
    if name.startswith(("propose_", "draft_", "suggest_")):
        return False
    if name.startswith(("call_wijerco_", "import_")):
        return False
    if name in ("remember_project_fact",):
        return False
    return True


async def run_agentic_turn(
    user_message: str,
    system_prompt: str,
    history: list[dict] | None = None,
    max_tier: int = 3,
    force_model_key: str | None = None,
    autonomous: bool = False,
    cost_task_type: str = "wijerco/agentic",
    tool_names: list[str] | tuple[str, ...] | None = None,
) -> AsyncGenerator[dict, None]:
    """One tool-using turn, checked by the Guard on the way out."""
    from .. import guard

    ae = _facade()
    said: list[str] = []
    acted = False
    async for ev in ae._agentic_turn(
        user_message,
        system_prompt,
        history,
        max_tier,
        force_model_key,
        autonomous,
        cost_task_type,
        tool_names,
    ):
        kind = ev.get("type")
        is_token = (kind == "token") or ("token" in ev and not ev.get("done"))
        is_end = (kind == "end") or (ev.get("done") is True)

        if is_token and ev.get("token"):
            said.append(str(ev.get("token") or ""))
        elif kind == "tool_result" and ev.get("ok"):
            tool_name = str(ev.get("tool") or "")
            if ae._is_effective_action_tool(tool_name):
                acted = True
        elif is_end:
            text = "".join(said)
            if not acted and guard.check_claims(text):
                guard.review_answer(text, acted=False)
                yield {"type": "token", "token": guard.CORRECTION, "done": False}
        yield ev


async def _agentic_turn(
    user_message: str,
    system_prompt: str,
    history: list[dict] | None = None,
    max_tier: int = 3,
    force_model_key: str | None = None,
    autonomous: bool = False,
    cost_task_type: str = "wijerco/agentic",
    tool_names: list[str] | tuple[str, ...] | None = None,
) -> AsyncGenerator[dict, None]:
    """Stream tool_call, tool_result, token, and end events for one agentic turn."""
    ae = _facade()
    history = history or []
    if tool_names is not None:
        wanted = set(tool_names)
        tools = [t for t in ae._LOCAL_TOOLS if t["name"] in wanted]
        name_map = {_sanitize(t["name"]): t["name"] for t in tools}
    else:
        tools, name_map = await ae.get_available_tools()

    from ..llm_registry import local_only

    if local_only():
        tools = []

    if not tools:
        from ..fallback_chain import stream_with_fallback

        async for ev in stream_with_fallback(user_message, system_prompt, history, max_tier=max_tier):
            yield ev
        return

    model_key = ae._pick_tool_model(user_message, system_prompt, max_tier, force_model_key)
    spec = ae.MODELS[model_key]
    try:
        from ..guard import on_model_call

        on_model_call(spec.provider, model_key)
    except Exception as exc:
        logger.debug("guard.on_model_call failed for %s: %s", model_key, exc)

    if spec.provider == "ollama":
        from ..fallback_chain import stream_with_fallback

        async for ev in stream_with_fallback(
            user_message,
            system_prompt,
            history,
            force_model_key=model_key,
            max_tier=max_tier,
        ):
            yield ev
        return

    system_prompt = (system_prompt or "") + ("" if tool_names is not None else _TOOL_USE_GUIDANCE)
    if autonomous:
        system_prompt += _AUTONOMOUS_GUIDANCE

    try:
        if spec.provider == "anthropic":
            async for ev in ae._anthropic_loop(
                spec,
                system_prompt,
                user_message,
                history,
                tools,
                name_map,
                autonomous=autonomous,
                cost_task_type=cost_task_type,
            ):
                yield ev
        else:
            async for ev in ae._openai_loop(
                spec,
                system_prompt,
                user_message,
                history,
                tools,
                name_map,
                autonomous=autonomous,
                cost_task_type=cost_task_type,
            ):
                yield ev
    except Exception as exc:
        yield {"type": "token", "token": f"[tool-agent error: {exc}]", "done": False}
        yield {
            "type": "end",
            "done": True,
            "model_key": model_key,
            "model_label": spec.label,
            "provider": spec.provider,
            "cost_usd": 0.0,
        }

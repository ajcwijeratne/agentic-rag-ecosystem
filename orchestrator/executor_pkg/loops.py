"""OpenAI-compatible and Anthropic tool-use loops."""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from ..context_hygiene import compact_messages, redact_secrets
from .tools import _anthropic_tools, _facade, _openai_tools

logger = logging.getLogger(__name__)


def _tool_call_for_history(tc: Any) -> dict:
    """A tool call as it goes back into the history (preserving Gemini extra_content signatures)."""
    out = {
        "id": tc.id,
        "type": "function",
        "function": {"name": tc.function.name, "arguments": tc.function.arguments},
    }
    extra = getattr(tc, "model_extra", None) or {}
    if isinstance(extra, dict) and extra.get("extra_content"):
        out["extra_content"] = extra["extra_content"]
    return out


def _chunk_text(text: str, size: int = 24):
    """Yield text in small chunks so the UI renders it progressively."""
    for i in range(0, len(text), size):
        yield text[i:i + size]


async def _openai_loop(
    spec,
    system,
    user,
    history,
    tools,
    name_map,
    autonomous: bool = False,
    cost_task_type: str = "wijerco/agentic",
):
    from openai import AsyncOpenAI
    from ..multi_llm import GOOGLE_OPENAI_BASE

    ae = _facade()
    if spec.provider == "deepseek":
        client = AsyncOpenAI(
            api_key=os.getenv("DEEPSEEK_API_KEY", ""),
            base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
        )
    elif spec.provider == "google":
        client = AsyncOpenAI(
            api_key=os.getenv("GOOGLE_API_KEY", ""),
            base_url=os.getenv("GOOGLE_OPENAI_BASE", GOOGLE_OPENAI_BASE),
        )
    else:
        client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY", ""))

    messages = ([{"role": "system", "content": system}] if system else []) + list(history) + [{"role": "user", "content": user}]
    oai_tools = _openai_tools(tools)
    in_tok = out_tok = 0

    def _record_cost(cost_usd: float) -> None:
        try:
            ae.cost_tracker.record(
                model_key=f"{spec.provider}/{spec.model_id}",
                model_label=spec.label,
                provider=spec.provider,
                task_type=cost_task_type,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=cost_usd,
                latency_ms=0,
                query=user,
            )
        except Exception as exc:
            logger.debug("cost_tracker.record failed in _openai_loop: %s", exc)

    max_iters = ae.MAX_TOOL_ITERS
    for i in range(max_iters + 1):
        final_turn = i == max_iters
        messages = compact_messages(messages)
        if final_turn:
            messages.append({
                "role": "user",
                "content": (
                    "You have used all your tool calls. Do not call any more tools. Using what "
                    "you have already found, write the complete final answer now."
                ),
            })
        resp = await client.chat.completions.create(
            model=spec.model_id,
            messages=messages,
            tools=oai_tools,
            tool_choice="none" if final_turn else "auto",
            max_tokens=spec.max_output,
        )
        if resp.usage:
            in_tok += resp.usage.prompt_tokens or 0
            out_tok += resp.usage.completion_tokens or 0
        msg = resp.choices[0].message

        if msg.tool_calls and not final_turn:
            messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [_tool_call_for_history(tc) for tc in msg.tool_calls],
            })
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except Exception as exc:
                    logger.debug("Invalid tool arguments JSON for %s: %s", tc.function.name, exc)
                    args = {}
                yield {"type": "tool_call", "tool": name_map.get(tc.function.name, tc.function.name), "args": args}
                result = await ae._execute(tc.function.name, args, name_map, autonomous=autonomous)
                yield {
                    "type": "tool_result",
                    "tool": name_map.get(tc.function.name, tc.function.name),
                    "ok": ae._tool_ran(result),
                }
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": redact_secrets(result)[:6000]})
            continue

        content = msg.content or ""
        for chunk in _chunk_text(content):
            yield {"type": "token", "token": chunk, "done": False}
        cost_usd = spec.estimated_cost_usd(in_tok, out_tok)
        _record_cost(cost_usd)
        yield {
            "type": "end",
            "done": True,
            "model_key": f"{spec.provider}/{spec.model_id}",
            "model_label": spec.label,
            "provider": spec.provider,
            "cost_usd": cost_usd,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
        }
        return

    cost_usd = spec.estimated_cost_usd(in_tok, out_tok)
    _record_cost(cost_usd)
    yield {"type": "token", "token": "[stopped after max tool iterations]", "done": False}
    yield {"type": "end", "done": True, "model_label": spec.label, "provider": spec.provider, "cost_usd": cost_usd}


async def _anthropic_loop(
    spec,
    system,
    user,
    history,
    tools,
    name_map,
    autonomous: bool = False,
    cost_task_type: str = "wijerco/agentic",
):
    import anthropic

    ae = _facade()
    client = anthropic.AsyncAnthropic(api_key=os.getenv("ANTHROPIC_API_KEY", ""))
    messages = list(history) + [{"role": "user", "content": user}]
    ant_tools = _anthropic_tools(tools)
    in_tok = out_tok = 0

    def _record_cost(cost_usd: float) -> None:
        try:
            ae.cost_tracker.record(
                model_key=f"anthropic/{spec.model_id}",
                model_label=spec.label,
                provider="anthropic",
                task_type=cost_task_type,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=cost_usd,
                latency_ms=0,
                query=user,
            )
        except Exception as exc:
            logger.debug("cost_tracker.record failed in _anthropic_loop: %s", exc)

    max_iters = ae.MAX_TOOL_ITERS
    for i in range(max_iters + 1):
        final_turn = i == max_iters
        messages = compact_messages(messages)
        resp = await client.messages.create(
            model=spec.model_id,
            max_tokens=spec.max_output,
            system=system or anthropic.NOT_GIVEN,
            messages=messages,
            tools=ant_tools,
            tool_choice={"type": "none"} if final_turn else anthropic.NOT_GIVEN,
        )
        in_tok += resp.usage.input_tokens
        out_tok += resp.usage.output_tokens

        if resp.stop_reason == "tool_use" and not final_turn:
            messages.append({"role": "assistant", "content": resp.content})
            tool_results = []
            for block in resp.content:
                if block.type == "tool_use":
                    yield {"type": "tool_call", "tool": name_map.get(block.name, block.name), "args": block.input}
                    result = await ae._execute(block.name, block.input, name_map, autonomous=autonomous)
                    yield {
                        "type": "tool_result",
                        "tool": name_map.get(block.name, block.name),
                        "ok": ae._tool_ran(result),
                    }
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": redact_secrets(result)[:6000],
                    })
            messages.append({"role": "user", "content": tool_results})
            continue

        text = "".join(b.text for b in resp.content if b.type == "text")
        for chunk in _chunk_text(text):
            yield {"type": "token", "token": chunk, "done": False}
        cost_usd = spec.estimated_cost_usd(in_tok, out_tok)
        _record_cost(cost_usd)
        yield {
            "type": "end",
            "done": True,
            "model_key": f"anthropic/{spec.model_id}",
            "model_label": spec.label,
            "provider": "anthropic",
            "cost_usd": cost_usd,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
        }
        return

    cost_usd = spec.estimated_cost_usd(in_tok, out_tok)
    _record_cost(cost_usd)
    yield {"type": "token", "token": "[stopped after max tool iterations]", "done": False}
    yield {"type": "end", "done": True, "model_label": spec.label, "provider": "anthropic", "cost_usd": cost_usd}

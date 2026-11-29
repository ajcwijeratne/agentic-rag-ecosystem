"""Phase 4 live check (29 Nov 2026): do the new draft and client models answer,
and does a tool call survive a round trip on each?

Run on wijerco from the repo folder with the brain's Python:
    .venv\\Scripts\\python.exe deploy\\phase4_model_check.py

Per model it makes two small calls (a few cents in all):
  1. a plain answer through the normal call path (multi_llm.call_model)
  2. a tool round trip through the agent tool loop (agent_executor), with one
     local tool, checking the model calls it and then answers with its result.
     Gemini 3 fails here without its thought signature; Claude 5.x needs its
     thinking blocks passed back and the tools kept on the last round.
Prints PASS or FAIL per line and exits 1 if anything failed.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)


async def plain(key: str) -> tuple[bool, str]:
    from orchestrator.multi_llm import call_model

    t0 = time.monotonic()
    r = await call_model("Reply with the single word: ready", force_model_key=key)
    ok = not r.error and "ready" in (r.content or "").lower()
    return ok, f"{(r.content or r.error or '')[:60]!r} in {time.monotonic() - t0:.1f}s, US${r.cost_usd:.4f}"


async def tool_round_trip(key: str) -> tuple[bool, str]:
    from orchestrator import agent_executor
    from orchestrator.llm_registry import MODELS

    spec = MODELS[key]
    tools = [{"name": "lookup_code", "description": "Return the secret code for a word.",
              "input_schema": {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}}]
    name_map = {"lookup_code": "lookup_code"}

    async def fake_execute(name, args, nm, autonomous=False):
        return json.dumps({"word": (args or {}).get("word"), "code": "4417-KEA"})

    agent_executor._execute = fake_execute
    loop = agent_executor._anthropic_loop if spec.provider == "anthropic" else agent_executor._openai_loop
    calls, text, err = 0, "", ""
    t0 = time.monotonic()
    try:
        async for ev in loop(spec, "Use the tool when asked for a code.",
                             "What is the secret code for the word 'harbour'? Use the lookup_code tool, then reply with the code.",
                             [], tools, name_map, cost_task_type="phase4/check"):
            if ev.get("type") == "tool_call":
                calls += 1
            elif ev.get("type") == "token":
                text += ev.get("token", "")
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {str(exc)[:200]}"
    ok = not err and calls >= 1 and "4417-KEA" in text
    return ok, (err or f"{calls} tool call(s), answer {text.strip()[:60]!r} in {time.monotonic() - t0:.1f}s")


async def main() -> int:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from orchestrator import model_policy

    failed = 0
    print("Model policy:", json.dumps(model_policy.describe()))
    for job in ("draft", "client"):
        key = model_policy.configured(job)
        if not key:
            print(f"SKIP {job}: on auto")
            continue
        for name, fn in (("answer", plain), ("tool round trip", tool_round_trip)):
            try:
                ok, detail = await fn(key)
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, f"{type(exc).__name__}: {str(exc)[:200]}"
            failed += 0 if ok else 1
            print(f"{'PASS' if ok else 'FAIL'} {job} {key} {name}: {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

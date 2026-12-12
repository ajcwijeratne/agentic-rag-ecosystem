"""Run the 10 WijerCo golden questions on several models and compare.

Phase 4 (29 Nov 2026): in November the live golden eval failed one question
(g-entry-point) on the small default model. This runs the same check as
tests/eval/test_rag_golden.py, without pytest, on:
  auto    the normal routing for /query answers (cheapest capable model)
  draft   the model set for drafts (AGENT_MODEL_DRAFT)
  client  the model set for client work (AGENT_MODEL_CLIENT)

Run on wijerco from the repo folder, where Qdrant holds wijerco_knowledge:
    .venv\\Scripts\\python.exe deploy\\golden_compare.py
A question passes when the answer has its expected facts and Aaron's style
check scores 0.5 or more. Prints one line per question and a total per model.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)


async def run(model_key: str | None) -> tuple[int, int, float, list[str]]:
    from harness.eval_suite import deterministic_score
    from harness.golden import GOLDEN, facts_present
    from orchestrator.context_assembler import CITATION_SYSTEM_PROMPT, assemble
    from orchestrator.fallback_chain import call_with_fallback
    from rag.retriever import search

    top_k = int(os.getenv("RAG_RETRIEVE_TOP_K", "12"))
    passed, cost, lines = 0, 0.0, []
    for item in GOLDEN:
        chunks = await search(item.question, top_k=top_k, collection="wijerco_knowledge")
        assembled = assemble(chunks, query=item.question)
        user = f"Context:\n{assembled['rendered']}\n\nQuery: {item.question}"
        resp = await call_with_fallback(user_message=user, system_prompt=CITATION_SYSTEM_PROMPT,
                                        max_tier=1, force_model_key=model_key)
        answer = resp.content or ""
        facts = facts_present(answer, item)
        style = deterministic_score(answer).score
        ok = facts and style >= 0.5 and not resp.error
        passed += 1 if ok else 0
        cost += float(resp.cost_usd or 0)
        why = "" if ok else (" error: " + str(resp.error)[:80] if resp.error
                             else " missing facts" if not facts else f" style {style:.2f}")
        if not facts and not resp.error:
            # Was the fact in the context at all? Tells search apart from the model.
            in_ctx = facts_present(assembled["rendered"], item)
            snippet = " ".join(answer.split())[:140]
            why += f"; fact in context: {'yes' if in_ctx else 'no'}; answer: {snippet}"

        lines.append(f"  {'PASS' if ok else 'FAIL'} {item.id} ({resp.model_label}){why}")
    return passed, len(GOLDEN), cost, lines


async def main() -> int:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from orchestrator import model_policy

    from rag import reranker, retriever
    print("reranker:", reranker.status()["backend"])
    targets = [("auto", None)] + [(job, model_policy.configured(job)) for job in ("draft", "client")]
    for name, key in targets:
        if name != "auto" and not key:
            print(f"{name}: on auto, skipped")
            continue
        try:
            passed, total, cost, lines = await run(key)
        except Exception as exc:  # noqa: BLE001
            print(f"{name} ({key or 'normal routing'}): could not run: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        if name == "auto":
            print("keyword index:", {c: len(t) for c, t in retriever._bm25_corpus.items()})
        print(f"{name} ({key or 'normal routing'}): {passed} of {total} passed, US${cost:.4f}")
        for line in lines:
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

"""Health, model registry/policy, token optimizer, prompt assistant, cost, and agent catalog routes."""

from __future__ import annotations

import asyncio
import os

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from common.security import require_admin
from ..llm_registry import MODELS
from ..prompt_assistant import improve_prompt
from ..token_optimizer import pick_model
from ..wijerco_roster import get_roster
from ..wijerco_router import DEPT_META

router = APIRouter()


def _main():
    from .. import main as _m

    return _m


def _orchestrator_dependencies() -> list[dict]:
    from common.health import agent_check, ollama_check, qdrant_check

    return [
        qdrant_check(),
        ollama_check(),
        agent_check("local_data", int(os.getenv("LOCAL_DATA_AGENT_PORT", "8001"))),
        agent_check("search", int(os.getenv("SEARCH_AGENT_PORT", "8002"))),
        agent_check("cloud", int(os.getenv("CLOUD_AGENT_PORT", "8003"))),
    ]


class ImprovePromptRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=8192)
    max_tier: int = 1


class OptimizeRequest(BaseModel):
    query: str
    max_tier: int = 3


@router.get("/health")
async def health():
    return {"status": "ok", "service": "agentic-rag-orchestrator"}


@router.get("/health/deep")
async def health_deep():
    """Probe Qdrant, Ollama, and the three sub-agents in parallel."""
    from common.health import deep_health

    return await deep_health(_main()._orchestrator_dependencies(), service="orchestrator")


@router.get("/health/qdrant")
async def health_qdrant():
    """Proxy Qdrant's health check so the browser UI can read it."""
    qdrant_url = os.getenv("QDRANT_URL", "http://localhost:6333")
    last_error: Exception | str | None = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(f"{qdrant_url}/healthz", timeout=3.0)
            if resp.status_code == 200:
                return {"status": "ok", "service": "qdrant"}
            last_error = f"qdrant returned HTTP {resp.status_code}"
        except Exception as exc:
            last_error = str(exc)
        if attempt == 0:
            await asyncio.sleep(0.5)
    raise HTTPException(status_code=503, detail=f"qdrant unavailable: {last_error}")


@router.get("/cost")
async def get_cost():
    """Return session cost summary — used by the command centre dashboard."""
    return _main().cost_tracker.session_summary()


@router.delete("/cost", dependencies=[Depends(require_admin)])
async def reset_cost():
    """Clear the session cost ledger."""
    _main().cost_tracker.clear()
    return {"status": "cleared"}


@router.get("/usage/monthly")
async def usage_monthly(months: int = 12):
    """Monthly usage rollup from the persistent ledger — powers the Admin tab."""
    return _main().cost_tracker.monthly_summary(months=months)


@router.post("/improve-prompt")
async def improve_prompt_endpoint(req: ImprovePromptRequest):
    """Rewrite a draft prompt to be clearer and more specific (cheap model)."""
    return await improve_prompt(req.prompt, max_tier=req.max_tier)


@router.get("/models/policy")
async def get_model_policy():
    """Which model each kind of agent job uses (Phase 4: draft and client)."""
    from .. import model_policy

    return model_policy.describe()


@router.get("/models")
async def get_models():
    """Return all models in the registry with availability flags."""
    result = {}
    for key, spec in MODELS.items():
        result[key] = {
            "label": spec.label,
            "provider": spec.provider,
            "tier": spec.tier,
            "available": spec.is_available(),
            "cost_input_per_m": spec.rates()[0],
            "cost_output_per_m": spec.rates()[1],
            "context_window": spec.context_window,
            "capabilities": list(spec.capabilities),
        }
    return result


@router.post("/optimize")
async def optimize_model(req: OptimizeRequest):
    """Dry-run the token optimizer: show chosen model and candidate cost comparison."""
    result = pick_model(req.query, max_tier=req.max_tier)
    return {
        "chosen_model": result.model_key,
        "chosen_label": result.model.label,
        "task_type": result.task_type,
        "estimated_cost_usd": result.estimated_cost_usd,
        "input_tokens": result.input_tokens,
        "expected_output": result.expected_output,
        "reason": result.reason,
        "all_candidates": [
            {"model": k, "cost_usd": round(c, 6)} for k, c in result.candidates_scored
        ],
    }


@router.get("/wijerco/roster")
async def wijerco_roster():
    """Full WijerCo org chart — departments and their named employee agents."""
    return get_roster()


@router.get("/agents")
async def list_agents():
    """Return metadata for all agents — used by the command centre UI."""
    rag_agents = {
        "local_data": {"label": "Local Data", "emoji": "📁", "color": "#6366f1", "port": 8001, "description": "Obsidian vault + Qdrant"},
        "search": {"label": "Web Search", "emoji": "🌐", "color": "#3b82f6", "port": 8002, "description": "SearXNG / Tavily"},
        "cloud": {"label": "Cloud Engine", "emoji": "☁️", "color": "#0ea5e9", "port": 8003, "description": "GCS / S3"},
        "indexer": {"label": "Indexer", "emoji": "🗂️", "color": "#64748b", "port": 8005, "description": "Vault embedding pipeline"},
        "retriever": {"label": "Retriever", "emoji": "🔍", "color": "#64748b", "port": 8006, "description": "Qdrant semantic search"},
        "whisper": {"label": "Whisper", "emoji": "🎙️", "color": "#8b5cf6", "port": 8007, "description": "Audio transcription"},
        "video": {"label": "Video", "emoji": "🎬", "color": "#ec4899", "port": 8008, "description": "FFmpeg / MoviePy"},
        "notifier": {"label": "Notifier", "emoji": "🔔", "color": "#f59e0b", "port": 8004, "description": "Apprise notifications"},
    }
    return {
        "wijerco": DEPT_META,
        "rag": rag_agents,
        "infrastructure": {
            "qdrant": {"label": "Qdrant", "port": 6333, "url": "http://localhost:6333/dashboard"},
            "ollama": {"label": "Ollama", "port": 11434},
            "n8n": {"label": "n8n", "port": 5678, "url": "http://localhost:5678"},
            "searxng": {"label": "SearXNG", "port": 8080, "url": "http://localhost:8080"},
        },
    }

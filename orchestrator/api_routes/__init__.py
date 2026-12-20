"""Domain API routers for the Agentic RAG Orchestrator."""

from __future__ import annotations

from fastapi import APIRouter

from . import health, operating_routes, ops, query, sessions


def build_api_router() -> APIRouter:
    router = APIRouter()
    router.include_router(health.router)
    router.include_router(ops.router)
    router.include_router(query.router)
    router.include_router(sessions.router)
    router.include_router(operating_routes.router)
    return router


__all__ = ["build_api_router", "health", "operating_routes", "ops", "query", "sessions"]

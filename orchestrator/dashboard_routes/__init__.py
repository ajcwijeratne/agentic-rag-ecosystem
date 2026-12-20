"""Dashboard sub-routers and vault helpers for Command Centre pages."""

from __future__ import annotations

from fastapi import APIRouter

from . import content, engagements, knowledge, today


def build_router() -> APIRouter:
    router = APIRouter(tags=["dashboard"])
    router.include_router(content.router)
    router.include_router(engagements.router)
    router.include_router(knowledge.router)
    router.include_router(today.router)
    return router


__all__ = ["build_router", "content", "engagements", "knowledge", "today"]

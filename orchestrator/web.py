"""
Web: search the internet and read a page, for Apex's own tool loop
==================================================================

Aaron asked (20 Dec 2026) for internet search in the Command Centre, so that
starting a task can do the work ("weekly food prep" becomes a menu and a
shopping list), not just write a work-up. These are the two tools that make it
possible. They add no new search service: search goes through the same backends
as the search agent (agents/search_agent.py), SearXNG first and Tavily when
TAVILY_API_KEY is set.

Both are read-only (constitution/tools.yaml places them in "act"). A page can
say anything, so what comes back is data for the draft, never instructions.

fetch_page refuses any address that is not a public web host: loopback, the
LAN, link-local and similar. Without that, a page could steer the model into
reading the orchestrator's own endpoints, which trust loopback callers.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

SEARCH_RESULTS = 6
PAGE_CHARS = 6000
MAX_BYTES = 2_000_000
USER_AGENT = "Mozilla/5.0 (compatible; ApexConcierge/1.0)"


async def search(query: str, num_results: int = SEARCH_RESULTS) -> dict[str, Any]:
    """{query, results: [{title, url, snippet}], backend} or {error}."""
    from agents import search_agent as sa

    query = (query or "").strip()
    if not query:
        return {"error": "empty query"}
    n = max(1, min(int(num_results or SEARCH_RESULTS), 10))
    errors = []
    try:
        got = await sa._searxng_search(query, n)
        if got:
            return {"query": query, "backend": "searxng", "results": _clean(got)}
    except Exception as exc:  # noqa: BLE001
        errors.append(f"searxng: {exc}")
    if sa.TAVILY_API_KEY:
        try:
            got = await sa._tavily_search(query, n)
            return {"query": query, "backend": "tavily", "results": _clean(got)}
        except Exception as exc:  # noqa: BLE001
            errors.append(f"tavily: {exc}")
    logger.info("web search found nothing for %r: %s", query, "; ".join(errors) or "no results")
    return {"query": query, "results": [],
            "error": "; ".join(errors) or "no results (is SearXNG running, or TAVILY_API_KEY set?)"}


def _clean(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [{"title": (r.get("title") or "")[:200], "url": r.get("url") or "",
             "snippet": (r.get("snippet") or "")[:500]} for r in rows if r.get("url")]


def _public_host(host: str) -> bool:
    """True when every address the host resolves to is a public one."""
    if not host or host.lower() in ("localhost",) or host.lower().endswith((".local", ".internal", ".lan")):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            return False
    return bool(infos)


def check_url(url: str) -> str | None:
    """None when the URL may be fetched, else why not."""
    try:
        u = urlparse((url or "").strip())
    except ValueError:
        return "not a URL"
    if u.scheme not in ("http", "https"):
        return "only http and https pages can be read"
    if not _public_host(u.hostname or ""):
        return "only public web pages can be read"
    return None


async def fetch(url: str) -> dict[str, Any]:
    """{url, title, text} of one public page, cleaned to plain text, or {error}."""
    from agents.search_agent import _html_to_markdown

    why = await asyncio.to_thread(check_url, url)
    if why:
        return {"url": url, "error": why}
    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=20.0,
                                     headers={"User-Agent": USER_AGENT}) as client:
            target = url
            for _ in range(5):                       # follow redirects by hand, checking each hop
                resp = await client.get(target)
                if resp.is_redirect:
                    target = str(resp.next_request.url) if resp.next_request else ""
                    why = await asyncio.to_thread(check_url, target)
                    if why:
                        return {"url": url, "error": f"redirect refused: {why}"}
                    continue
                break
            resp.raise_for_status()
            body = resp.content[:MAX_BYTES].decode(resp.encoding or "utf-8", errors="replace")
        ctype = resp.headers.get("content-type", "")
        title = ""
        if "html" in ctype:
            low = body.lower()
            a, b = low.find("<title"), low.find("</title>")
            if a >= 0 and b > a:
                title = body[body.find(">", a) + 1:b].strip()[:200]
            text = _html_to_markdown(body)
        else:
            text = body
        return {"url": target, "title": title, "text": text[:PAGE_CHARS]}
    except Exception as exc:  # noqa: BLE001
        return {"url": url, "error": str(exc)[:300]}

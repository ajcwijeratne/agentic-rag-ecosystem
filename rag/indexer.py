"""
Vault Indexer — reads all Markdown files from the Obsidian vault,
chunks them, embeds them, and upserts into Qdrant.

Also exposes a FastAPI service on port 8005 so the LocalDataAgent
can trigger re-indexing remotely.

Usage:
  # One-off index
  python -m rag.indexer --vault ~/ObsidianVault

  # As a service
  python -m rag.indexer --serve
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel

from dotenv import load_dotenv

from .embedder import embed_batch

# Load .env so CLI and service runs honour OBSIDIAN_VAULT_PATH and friends
# (matches the convention in main.py, daemon.py, llm_registry.py).
load_dotenv()

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

QDRANT_URL: str        = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_COLLECTION: str = os.getenv("QDRANT_COLLECTION", "obsidian_vault")
VAULT_PATH: Path       = Path(os.getenv("OBSIDIAN_VAULT_PATH", str(Path.home() / "ObsidianVault")))
WIJERCO_PATH: Path     = Path(os.getenv("WIJERCO_PATH", r"C:\Users\ajwij\Claude Cowork\WijerCo"))
WIJERCO_COLLECTION: str = os.getenv("WIJERCO_COLLECTION", "wijerco_knowledge")
CHUNK_SIZE: int        = int(os.getenv("CHUNK_SIZE", "400"))       # words
CHUNK_OVERLAP: int     = int(os.getenv("CHUNK_OVERLAP", "50"))     # words
MIN_CHUNK_WORDS: int   = int(os.getenv("MIN_CHUNK_WORDS", "120"))  # target minimum before emitting
PORT: int              = int(os.getenv("INDEXER_PORT", "8005"))
VECTOR_DIM: int        = 768
KB_RUNS_PATH: Path     = Path(os.getenv("KB_RUNS_PATH", str(Path(__file__).resolve().parent.parent / "data" / "kb_index_runs.jsonl")))


def _record_run(
    collection: str,
    docs: int,
    chunks: int,
    duration_s: float,
    *,
    chunks_embedded: int = 0,
    chunks_removed: int = 0,
    chunks_unchanged: int | None = None,
    full: bool = False,
) -> dict[str, Any]:
    """Append one index-run record so the Command Centre reports real
    last-indexed times and incremental delta stats. Best-effort: an unwritable
    path never fails a run."""
    if chunks_unchanged is None:
        chunks_unchanged = max(0, chunks - chunks_embedded)
    rec = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "collection": collection,
        "docs": docs,
        "chunks": chunks,
        "chunks_total": chunks,
        "chunks_embedded": chunks_embedded,
        "chunks_removed": chunks_removed,
        "chunks_unchanged": chunks_unchanged,
        "full": bool(full),
        "duration_s": round(duration_s, 1),
    }
    try:
        KB_RUNS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with KB_RUNS_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except Exception as exc:
        print(f"[indexer] Could not record run: {exc}")
    return rec


def last_index_runs() -> dict[str, dict[str, Any]]:
    """Return the most recent recorded run per collection from KB_RUNS_PATH."""
    runs: dict[str, dict[str, Any]] = {}
    try:
        if not KB_RUNS_PATH.exists():
            return runs
        for line in KB_RUNS_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            coll = rec.get("collection")
            if coll:
                runs[str(coll)] = rec
    except Exception:
        pass
    return runs


# ---------------------------------------------------------------------------
# Qdrant helpers
# ---------------------------------------------------------------------------

async def ensure_collection(collection: str | None = None) -> None:
    """Create the Qdrant collection if it doesn't already exist."""
    target = collection or QDRANT_COLLECTION
    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{QDRANT_URL}/collections/{target}", timeout=10.0)
        if resp.status_code == 200:
            print(f"[indexer] Collection '{target}' already exists.")
            return

        resp = await client.put(
            f"{QDRANT_URL}/collections/{target}",
            json={
                "vectors": {
                    "size": VECTOR_DIM,
                    "distance": "Cosine",
                }
            },
            timeout=15.0,
        )
        resp.raise_for_status()
        print(f"[indexer] Created collection '{target}'.")


try:
    from common.retry import async_retry
except Exception:  # pragma: no cover
    def async_retry(*a, **k):
        def _wrap(fn):
            return fn
        return _wrap


@async_retry()
async def upsert_points(points: list[dict[str, Any]], collection: str | None = None) -> None:
    """Batch upsert a list of Qdrant point dicts. Retries on transient errors."""
    target = collection or QDRANT_COLLECTION
    async with httpx.AsyncClient() as client:
        resp = await client.put(
            f"{QDRANT_URL}/collections/{target}/points",
            json={"points": points},
            timeout=60.0,
        )
        resp.raise_for_status()


async def existing_texts(collection: str = QDRANT_COLLECTION) -> dict[str, str]:
    """Return {point_id: chunk text} for every point already in the collection.
    Empty if the collection cannot be read, which makes the next run a full one."""
    out: dict[str, str] = {}
    offset: Any = None
    try:
        async with httpx.AsyncClient() as client:
            while True:
                body: dict[str, Any] = {"limit": 1000, "with_payload": ["text"], "with_vector": False}
                if offset is not None:
                    body["offset"] = offset
                resp = await client.post(f"{QDRANT_URL}/collections/{collection}/points/scroll", json=body, timeout=60.0)
                resp.raise_for_status()
                result = resp.json().get("result") or {}
                for pt in result.get("points") or []:
                    out[str(pt.get("id"))] = (pt.get("payload") or {}).get("text", "")
                offset = result.get("next_page_offset")
                if offset is None:
                    break
    except Exception as exc:
        print(f"[indexer] Could not read existing points ({exc}); embedding everything.")
        return {}
    return out


@async_retry()
async def delete_points(ids: list[str], collection: str = QDRANT_COLLECTION) -> None:
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{QDRANT_URL}/collections/{collection}/points/delete",
            json={"points": ids}, timeout=60.0,
        )
        resp.raise_for_status()


# ---------------------------------------------------------------------------
# Chunking & Stable Chunk IDs
# ---------------------------------------------------------------------------

def chunk_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    words = text.split()
    step = max(1, chunk_size - overlap)
    chunks, i = [], 0
    while i < len(words):
        chunks.append(" ".join(words[i : i + chunk_size]))
        if i + chunk_size >= len(words):
            break
        i += step
    return chunks


_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*\S)\s*$")
_DIVIDER_RE = re.compile(r"^\s*(?:---+|\*\*\*+|___+)\s*$")


def _split_preserving_structure(body: str, chunk_size: int, overlap: int) -> list[str]:
    """Split a Markdown block into chunks of at most `chunk_size` words with
    `overlap` words between consecutive windows, while preserving line breaks
    (paragraphs, Markdown tables, bullet lists, code fences)."""
    stripped = body.strip()
    if not stripped:
        return []

    total_words = len(stripped.split())
    if total_words <= chunk_size:
        return [stripped]

    step = max(1, chunk_size - max(0, overlap))
    lines = stripped.splitlines()

    # Tokenize into (token_or_sep, is_word) keeping newlines intact.
    units: list[str] = []
    word_unit_indices: list[int] = []
    for li, line in enumerate(lines):
        if li > 0:
            units.append("\n")
        parts = re.split(r"(\S+)", line)
        for part in parts:
            if not part:
                continue
            if not part.isspace():
                word_unit_indices.append(len(units))
            units.append(part)

    n_words = len(word_unit_indices)
    if n_words == 0:
        return []
    if n_words <= chunk_size:
        return [stripped]

    pieces: list[str] = []
    i = 0
    while i < n_words:
        end_w = min(i + chunk_size, n_words)
        u_start = word_unit_indices[i]
        u_end = word_unit_indices[end_w - 1]
        piece = "".join(units[u_start : u_end + 1]).strip()
        if piece:
            pieces.append(piece)
        if end_w >= n_words:
            break
        i += step
    return pieces


def chunk_with_sections(
    text: str,
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
    min_chunk_words: int | None = None,
) -> list[tuple[str, str]]:
    """Chunk Markdown into (chunk_text, section_heading) pairs.

    Heading-aware and structure-preserving:
      * Splits on Markdown headings; each chunk carries its immediate heading
        as the section, and a heading breadcrumb (title > section > subsection)
        is prefixed onto the chunk text so section context is embedded with it.
      * Preserves internal Markdown newlines (tables, bullet lists, paragraphs)
        instead of flattening whitespace.
      * Packs consecutive paragraphs within a section up to `chunk_size` (with
        overlap between chunks when a section exceeds `min_chunk_words` /
        `chunk_size`) rather than emitting tiny 25-word zero-overlap fragments.
      * Keeps standalone horizontal rules ('---') separate so `indexable_chunks`
        can drop them cleanly without polluting prose chunks.
    """
    if min_chunk_words is None:
        min_chunk_words = min(MIN_CHUNK_WORDS, max(40, chunk_size // 2))

    # 1. Split into heading blocks, tracking the heading breadcrumb.
    stack: list[tuple[int, str]] = []
    blocks: list[tuple[str, str, list[str]]] = []   # (breadcrumb, heading, body_lines)
    current_lines: list[str] = []

    def _flush_block() -> None:
        if any(l.strip() for l in current_lines):
            crumb = " > ".join(h for _, h in stack)
            imm = stack[-1][1] if stack else ""
            blocks.append((crumb, imm, list(current_lines)))

    for line in text.splitlines():
        m = _HEADING_RE.match(line)
        if m:
            _flush_block()
            current_lines = []
            level = len(m.group(1))
            heading = m.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, heading))
        else:
            current_lines.append(line)
    _flush_block()

    pairs: list[tuple[str, str]] = []

    def _emit(crumb: str, heading: str, body: str) -> None:
        for piece in _split_preserving_structure(body, chunk_size=chunk_size, overlap=overlap):
            pairs.append((f"{crumb}\n\n{piece}" if crumb else piece, heading))

    # 2. Within each block, group paragraphs (blank-line separated) into chunks.
    for crumb, heading, lines in blocks:
        paragraphs: list[str] = []
        buf: list[str] = []
        for l in lines:
            if l.strip() == "":
                if buf:
                    paragraphs.append("\n".join(buf))
                    buf = []
            elif _DIVIDER_RE.match(l):
                if buf:
                    paragraphs.append("\n".join(buf))
                    buf = []
                paragraphs.append(l.strip())
            else:
                buf.append(l)
        if buf:
            paragraphs.append("\n".join(buf))

        acc: list[str] = []
        acc_words = 0
        for p in paragraphs:
            if _DIVIDER_RE.match(p):
                if acc:
                    _emit(crumb, heading, "\n\n".join(acc))
                    acc, acc_words = [], 0
                _emit(crumb, heading, p)
                continue

            p_words = len(p.split())
            # Flush accumulated paragraphs once we have a substantial chunk and
            # adding the next paragraph would push past the target chunk_size.
            if acc and acc_words >= min_chunk_words and (acc_words + p_words) > chunk_size:
                # Carry trailing overlap words from the end of `acc` into the next
                # group if `overlap > 0` so context isn't lost across paragraph splits.
                full_body = "\n\n".join(acc)
                _emit(crumb, heading, full_body)
                if overlap > 0:
                    tail_pieces = _split_preserving_structure(full_body, chunk_size=overlap, overlap=0)
                    # Take the last `overlap` words preserving structure
                    all_words = full_body.split()
                    if len(all_words) > overlap:
                        tail_str = " ".join(all_words[-overlap:])
                    else:
                        tail_str = tail_pieces[-1] if tail_pieces else ""
                    acc = [tail_str, p] if tail_str else [p]
                    acc_words = len(tail_str.split()) + p_words
                else:
                    acc = [p]
                    acc_words = p_words
            else:
                acc.append(p)
                acc_words += p_words

        if acc:
            _emit(crumb, heading, "\n\n".join(acc))

    return pairs


def indexable_chunks(text: str) -> list[tuple[int, str, str]]:
    """(position, chunk, section) for every chunk worth indexing.

    Heading-only chunks (a section's '---' divider) are left out. The position
    still counts them, so legacy positional point ids of the chunks that remain
    do not move."""
    from .schema import is_heading_only
    return [(j, chunk, section) for j, (chunk, section) in enumerate(chunk_with_sections(text))
            if not is_heading_only(chunk, section)]


def make_chunk_id(rel_path: str, chunk: str, occurrence: int = 0, prefix: str = "") -> str:
    """Content-addressed deterministic UUIDv5 for a chunk within a file.

    Because the ID hashes `(prefix, rel_path, occurrence, chunk)`, inserting or
    editing text at the top of a file never shifts the IDs of unchanged chunks
    further down the file — avoiding cascading re-embeds.
    """
    digest = hashlib.sha1(chunk.encode("utf-8", "replace")).hexdigest()[:16]
    ns_prefix = f"{prefix}::" if prefix else ""
    key = f"{ns_prefix}{rel_path}::{digest}" if occurrence == 0 else f"{ns_prefix}{rel_path}::{digest}::{occurrence}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, key))


def _legacy_positional_id(rel_path: str, pos: int, prefix: str = "") -> str:
    ns_prefix = f"{prefix}::" if prefix else ""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ns_prefix}{rel_path}::{pos}"))


def _assign_chunk_ids(
    rel_path: str,
    indexed: list[tuple[int, str, str]],
    existing: dict[str, str],
    prefix: str = "",
) -> list[tuple[str, str, str]]:
    """Assign `(chunk_id, chunk_text, section)` for each chunk of a file.

    1. Reuses an existing Qdrant point ID whenever its stored text already matches
       `chunk` (supporting seamless zero-re-embed migration from legacy positional
       `rel_path::j` IDs).
    2. If a chunk changed in-place at position `pos` where `legacy_id` exists in
       `existing` and no other chunk in this file claims `legacy_id`, overwrites
       `legacy_id` in-place rather than leaving a delete+insert pair.
    3. Otherwise assigns content-addressed `make_chunk_id`, so inserting or editing
       at the top of a file never shifts or re-embeds unchanged chunks below.
    """
    seen_counts: dict[str, int] = {}
    pre_items: list[tuple[int, str, str, str, str]] = []
    matched_existing_ids: set[str] = set()

    for pos, chunk, section in indexed:
        occ = seen_counts.get(chunk, 0)
        seen_counts[chunk] = occ + 1
        content_id = make_chunk_id(rel_path, chunk, occurrence=occ, prefix=prefix)
        legacy_id = _legacy_positional_id(rel_path, pos, prefix=prefix)
        if content_id in existing and existing[content_id] == chunk and content_id not in matched_existing_ids:
            matched_existing_ids.add(content_id)
        elif legacy_id in existing and existing[legacy_id] == chunk and legacy_id not in matched_existing_ids:
            matched_existing_ids.add(legacy_id)
        pre_items.append((pos, chunk, section, content_id, legacy_id))

    assigned: list[tuple[str, str, str]] = []
    used_ids: set[str] = set()

    for pos, chunk, section, content_id, legacy_id in pre_items:
        if content_id in existing and existing[content_id] == chunk and content_id not in used_ids:
            cid = content_id
        elif legacy_id in existing and existing[legacy_id] == chunk and legacy_id not in used_ids:
            cid = legacy_id
        elif (
            legacy_id in existing
            and legacy_id not in matched_existing_ids
            and legacy_id not in used_ids
        ):
            cid = legacy_id
        else:
            cid = content_id

        used_ids.add(cid)
        assigned.append((cid, chunk, section))

    return assigned


def _mtime_iso(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
    except Exception:
        return ""


# Folders never indexed: retired content (_archive), Obsidian's own state,
# its trash, and Syncthing's file versions.
_SKIP_DIRS = {"_archive", ".obsidian", ".trash", ".stversions"}


def load_vault(vault: Path) -> list[tuple[str, str, str]]:
    """Returns list of (relative_path, text, modified_at_iso) for all .md files,
    skipping _SKIP_DIRS at any depth. Archived notes stayed searchable until
    22 Nov 2026, so retired placeholder content could reach answers."""
    results = []
    for md_file in vault.rglob("*.md"):
        try:
            rel = md_file.relative_to(vault).as_posix()
            if any(part in _SKIP_DIRS for part in rel.split("/")[:-1]):
                continue
            text = md_file.read_text(encoding="utf-8", errors="replace")
            results.append((rel, text, _mtime_iso(md_file)))
        except Exception as exc:
            print(f"[indexer] Could not read {md_file}: {exc}")
    return results


# ---------------------------------------------------------------------------
# Main indexing routine
# ---------------------------------------------------------------------------

def extra_dirs() -> list[tuple[str, Path]]:
    """Folders indexed into the vault collection alongside the vault, as
    (label, path). Their files appear as "<label>/<relative path>", so answers
    show where a chunk came from. KB_EXTRA_DIRS="label=path;label=path";
    the default adds the Google Drive copy (orchestrator/google_drive.py)
    when it exists. Folders that do not exist are skipped."""
    default_drive = os.getenv("GOOGLE_DRIVE_MIRROR", "").strip() or str(
        Path(__file__).resolve().parent.parent.parent / "drive-mirror")
    raw = os.getenv("KB_EXTRA_DIRS", f"drive={default_drive}")
    out: list[tuple[str, Path]] = []
    for part in raw.split(";"):
        label, _, path = part.partition("=")
        label, path = label.strip(), path.strip()
        if label and path and Path(path).is_dir():
            out.append((label, Path(path)))
    return out


async def index_vault(vault: Path = VAULT_PATH, full: bool = False) -> dict[str, Any]:
    """Index the vault. Only new or changed chunks are embedded, and chunks of
    deleted or shortened notes are removed; full=True (or INDEX_FULL=1)
    re-embeds everything. Until 21 Nov 2026 every run embedded every chunk,
    which on a CPU-only machine took longer than the 15-minute gateway limit."""
    t0 = time.monotonic()
    full = full or os.getenv("INDEX_FULL", "0").strip().lower() in ("1", "true", "yes", "on")
    await ensure_collection(QDRANT_COLLECTION)

    notes = [(rel, text, mod, "vault") for rel, text, mod in load_vault(vault)]
    if not notes:
        return {"status": "error", "message": f"No .md files found in {vault}"}
    extras: dict[str, int] = {}
    for label, path in extra_dirs():
        found = load_vault(path)
        extras[label] = len(found)
        notes += [(f"{label}/{rel}", text, mod, label) for rel, text, mod in found]

    existing = {} if full else await existing_texts(QDRANT_COLLECTION)

    all_chunks: list[str]              = []
    all_metadata: list[dict[str, Any]] = []

    for rel_path, text, modified_at, source in notes:
        indexed = indexable_chunks(text)
        for chunk_id, chunk, section in _assign_chunk_ids(rel_path, indexed, existing):
            all_chunks.append(chunk)
            all_metadata.append({
                "file":        rel_path,
                "text":        chunk,
                "section":     section,
                "modified_at": modified_at,
                "chunk_id":    chunk_id,
                "collection":  QDRANT_COLLECTION,
                "source":      source,
            })

    todo = [i for i, meta in enumerate(all_metadata) if existing.get(meta["chunk_id"]) != all_chunks[i]]
    unchanged = len(all_chunks) - len(todo)
    print(f"[indexer] {len(all_chunks)} chunks from {len(notes)} notes; "
          f"{len(todo)} new or changed, {unchanged} unchanged")
    vectors = await embed_batch([all_chunks[i] for i in todo]) if todo else []

    points = [
        {
            "id":      all_metadata[i]["chunk_id"],
            "vector":  vec,
            "payload": all_metadata[i],
        }
        for i, vec in zip(todo, vectors)
    ]

    # Remove chunks that no longer exist (deleted notes, shortened notes, replaced chunks).
    # Guard: a half-synced vault must not wipe the index, so skip removal when
    # this run produces fewer than half as many chunks as are already indexed.
    removed = 0
    if existing:
        current_ids = {meta["chunk_id"] for meta in all_metadata}
        stale = [pid for pid in existing if pid not in current_ids]
        if stale and len(current_ids) >= 0.5 * len(existing):
            for i in range(0, len(stale), 500):
                await delete_points(stale[i : i + 500], QDRANT_COLLECTION)
            removed = len(stale)
        elif stale:
            print(f"[indexer] Not removing {len(stale)} stale chunks: this run saw too few files.")

    # Upsert in batches of 256
    batch_size = 256
    for i in range(0, len(points), batch_size):
        await upsert_points(points[i : i + batch_size], collection=QDRANT_COLLECTION)
        print(f"[indexer] Upserted {min(i + batch_size, len(points))}/{len(points)} points")

    # Update the retriever's BM25 corpus for hybrid search (this collection only)
    try:
        from .retriever import update_bm25_corpus
        update_bm25_corpus(all_chunks, all_metadata, collection=QDRANT_COLLECTION)
        print(f"[indexer] BM25 corpus updated ({len(all_chunks)} docs)")
    except Exception as exc:
        print(f"[indexer] Warning: could not update BM25 corpus: {exc}")

    duration_s = round(time.monotonic() - t0, 1)
    _record_run(
        QDRANT_COLLECTION,
        len(notes),
        len(all_chunks),
        duration_s,
        chunks_embedded=len(points),
        chunks_removed=removed,
        chunks_unchanged=unchanged,
        full=full,
    )

    return {
        "status":           "ok",
        "notes_indexed":    len(notes),
        "extra_dirs":       extras,
        "chunks_total":     len(all_chunks),
        "chunks_embedded":  len(points),
        "chunks_unchanged": unchanged,
        "chunks_removed":   removed,
        "duration_s":       duration_s,
        "full":             full,
        "collection":       QDRANT_COLLECTION,
    }


# ---------------------------------------------------------------------------
# WijerCo knowledge base indexing
# ---------------------------------------------------------------------------

# Client knowledge base — the material RAG answers should draw on.
_WIJERCO_KB_DIRS = [
    "KNOWLEDGE BASE",
    "ABOUT ME",
]
# Agent role definitions — operational config. Kept out of the client KB so they
# don't pollute retrieval for client-facing questions; indexed separately.
_WIJERCO_AGENT_DIRS = [
    "AGENTS/departments",
    "AGENTS/subagents",
]
WIJERCO_AGENTS_COLLECTION: str = os.getenv("WIJERCO_AGENTS_COLLECTION", "wijerco_agents")


async def index_wijerco(
    wijerco_path: Path = WIJERCO_PATH,
    dirs: list[str] | None = None,
    collection: str | None = None,
    full: bool = False,
) -> dict[str, Any]:
    """
    Index the WijerCo knowledge base into a dedicated Qdrant collection
    ('wijerco_knowledge') so RAG queries can retrieve WijerCo-specific context.

    Indexes:
      KNOWLEDGE BASE/*.md      — WijerCo offer, positioning, sector, competitors
      AGENTS/departments/*.md  — department role definitions
      AGENTS/subagents/*.md    — subagent role definitions
      ABOUT ME/*.md            — Aaron's voice, company context
    """
    t0 = time.monotonic()
    full = full or os.getenv("INDEX_FULL", "0").strip().lower() in ("1", "true", "yes", "on")
    dirs = dirs if dirs is not None else _WIJERCO_KB_DIRS
    collection = collection or WIJERCO_COLLECTION
    await ensure_collection(collection)

    # Collect all markdown files from target dirs
    all_files: list[tuple[str, str, str]] = []
    for subdir in dirs:
        target = wijerco_path / subdir
        if not target.exists():
            print(f"[indexer] Skipping missing dir: {target}")
            continue
        for md_file in target.rglob("*.md"):
            try:
                rel = md_file.relative_to(wijerco_path).as_posix()
                if any(part in _SKIP_DIRS for part in rel.split("/")[:-1]):
                    continue
                text = md_file.read_text(encoding="utf-8", errors="replace")
                all_files.append((rel, text, _mtime_iso(md_file)))
            except Exception as exc:
                print(f"[indexer] Could not read {md_file}: {exc}")

    if not all_files:
        return {
            "status":  "error",
            "message": f"No .md files found in WijerCo dirs under {wijerco_path}",
        }

    existing = {} if full else await existing_texts(collection)

    all_chunks:   list[str]            = []
    all_metadata: list[dict[str, Any]] = []

    for rel_path, text, modified_at in all_files:
        indexed = indexable_chunks(text)
        for chunk_id, chunk, section in _assign_chunk_ids(rel_path, indexed, existing, prefix="wijerco"):
            all_chunks.append(chunk)
            all_metadata.append({
                "file":        rel_path,
                "text":        chunk,
                "section":     section,
                "modified_at": modified_at,
                "chunk_id":    chunk_id,
                "collection":  collection,
                "source":      "wijerco",
            })

    # Embed only new or changed chunks and remove ones that no longer exist,
    # as the vault index does.
    todo = [i for i, meta in enumerate(all_metadata) if existing.get(meta["chunk_id"]) != all_chunks[i]]
    unchanged = len(all_chunks) - len(todo)
    print(f"[indexer] {len(all_chunks)} WijerCo chunks from {len(all_files)} files; "
          f"{len(todo)} new or changed, {unchanged} unchanged")
    vectors = await embed_batch([all_chunks[i] for i in todo]) if todo else []

    points = [
        {
            "id":      all_metadata[i]["chunk_id"],
            "vector":  vec,
            "payload": all_metadata[i],
        }
        for i, vec in zip(todo, vectors)
    ]

    removed = 0
    if existing:
        current_ids = {meta["chunk_id"] for meta in all_metadata}
        stale = [pid for pid in existing if pid not in current_ids]
        if stale and len(current_ids) >= 0.5 * len(existing):
            for i in range(0, len(stale), 500):
                await delete_points(stale[i : i + 500], collection)
            removed = len(stale)
        elif stale:
            print(f"[indexer] Not removing {len(stale)} stale WijerCo chunks: this run saw too few files.")

    batch_size = 256
    for i in range(0, len(points), batch_size):
        await upsert_points(points[i : i + batch_size], collection=collection)
        print(f"[indexer] WijerCo upserted {min(i + batch_size, len(points))}/{len(points)}")

    # Also update BM25 corpus for hybrid search on the WijerCo collection
    try:
        from .retriever import update_bm25_corpus
        update_bm25_corpus(all_chunks, all_metadata, collection=collection)
    except Exception as exc:
        print(f"[indexer] BM25 update warning: {exc}")

    duration_s = round(time.monotonic() - t0, 1)
    _record_run(
        collection,
        len(all_files),
        len(all_chunks),
        duration_s,
        chunks_embedded=len(points),
        chunks_removed=removed,
        chunks_unchanged=unchanged,
        full=full,
    )

    return {
        "status":           "ok",
        "files_indexed":    len(all_files),
        "notes_indexed":    len(all_files),
        "chunks_total":     len(all_chunks),
        "chunks_embedded":  len(points),
        "chunks_unchanged": unchanged,
        "chunks_removed":   removed,
        "duration_s":       duration_s,
        "full":             full,
        "collection":       collection,
        "wijerco_path":     str(wijerco_path),
    }


# ---------------------------------------------------------------------------
# FastAPI service
# ---------------------------------------------------------------------------

from fastapi import Depends
from fastapi.middleware.cors import CORSMiddleware
from common.security import require_api_key, cors_kwargs, bind_host
app = FastAPI(title="Vault Indexer Service", dependencies=[Depends(require_api_key)])
app.add_middleware(CORSMiddleware, **cors_kwargs())


class IndexRequest(BaseModel):
    vault_path: str = str(VAULT_PATH)
    full: bool = False


class WijerCoIndexRequest(BaseModel):
    wijerco_path: str = str(WIJERCO_PATH)
    full: bool = False
    include_agents: bool = True


@app.post("/index")
async def trigger_index(req: IndexRequest):
    result = await index_vault(Path(req.vault_path), full=req.full)
    return result


@app.post("/index/wijerco")
async def trigger_wijerco_index(req: WijerCoIndexRequest):
    """Index the WijerCo knowledge base into `wijerco_knowledge` AND the agent
    role definitions (`_WIJERCO_AGENT_DIRS`) into `wijerco_agents`, matching
    `python -m rag.indexer --wijerco`."""
    root = Path(req.wijerco_path)
    kb = await index_wijerco(
        root,
        dirs=_WIJERCO_KB_DIRS,
        collection=WIJERCO_COLLECTION,
        full=req.full,
    )
    if req.include_agents and any((root / d).exists() for d in _WIJERCO_AGENT_DIRS):
        agents = await index_wijerco(
            root,
            dirs=_WIJERCO_AGENT_DIRS,
            collection=WIJERCO_AGENTS_COLLECTION,
            full=req.full,
        )
        kb["agents"] = agents
    return kb


@app.get("/index/status")
def index_status():
    """Return latest recorded index-run delta stats per collection."""
    return {"status": "ok", "runs": last_index_runs()}


@app.get("/health")
def health():
    return {"status": "ok", "service": "indexer", "runs": last_index_runs()}


@app.get("/health/deep")
async def health_deep():
    from common.health import deep_health, qdrant_check
    return await deep_health([qdrant_check()], service="indexer")


@app.on_event("startup")
async def _startup_checks():
    from common.health import qdrant_check
    from common.startup import require_dependencies
    await require_dependencies([qdrant_check()], service="indexer")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Obsidian Vault Indexer")
    parser.add_argument("--vault", default=str(VAULT_PATH), help="Path to Obsidian vault")
    parser.add_argument("--wijerco", action="store_true", help="Index WijerCo KB instead of vault")
    parser.add_argument("--full", action="store_true", help="Re-embed all chunks")
    parser.add_argument("--serve", action="store_true", help="Run as FastAPI service")
    args = parser.parse_args()

    if args.serve:
        uvicorn.run("rag.indexer:app", host=bind_host(), port=PORT, reload=False)
    elif args.wijerco:
        async def _index_wijerco_all():
            kb = await index_wijerco(dirs=_WIJERCO_KB_DIRS, collection=WIJERCO_COLLECTION, full=args.full)
            print(f"[indexer] KB -> {kb}")
            agents = await index_wijerco(dirs=_WIJERCO_AGENT_DIRS, collection=WIJERCO_AGENTS_COLLECTION, full=args.full)
            print(f"[indexer] Agents -> {agents}")
        asyncio.run(_index_wijerco_all())
    else:
        asyncio.run(index_vault(Path(args.vault), full=args.full))

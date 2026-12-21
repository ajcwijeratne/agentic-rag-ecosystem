"""Versioned Office (DOCX/PPTX) and PDF rendering helpers for deliverables."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from ..doc_types import DOC_TYPES
from .models import _VERSION_RE, _facade, _files_dir, _today, _vault_rel


def _render_module():
    from media import doc_render

    return doc_render


def versions(did: str) -> list[dict[str, Any]]:
    folder = _files_dir(did)
    if not folder.is_dir():
        return []
    by_version: dict[int, dict[str, Any]] = {}
    for path in folder.iterdir():
        m = _VERSION_RE.search(path.name)
        if not m or not path.name.startswith(f"{did}-v"):
            continue
        n, ext = int(m.group(1)), m.group(2).lower()
        stat = path.stat()
        by_version.setdefault(n, {"version": n})[ext] = {
            "name": path.name,
            "bytes": stat.st_size,
            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        }
    return [by_version[k] for k in sorted(by_version, reverse=True)]


def _next_version(did: str) -> int:
    existing = _facade().versions(did)
    return (existing[0]["version"] + 1) if existing else 1


def _meta_for(did: str, fm: dict[str, Any], version: int, final: bool) -> dict[str, Any]:
    spec = DOC_TYPES.get(str(fm.get("doc_type") or ""), {})
    return {
        "title": fm.get("title") or did,
        "type_label": spec.get("label") or fm.get("type") or "Deliverable",
        "client": fm.get("client") or fm.get("project") or "",
        "audience": fm.get("audience") or "",
        "date": _today(),
        "version": version,
        "status": "final" if final else "draft",
        "deliverable_id": did,
    }


def render_version(did: str, *, final: bool = False) -> dict[str, Any]:
    """Render the note body as the next version. Never overwrites."""
    dl = _facade()
    dr = dl._render_module()
    _path, fm, body = dl.read_note(did)
    ext = "pptx" if fm.get("doc_type") == "slide_deck" else "docx"
    version = _next_version(did)
    out = _files_dir(did) / f"{did}-v{version}.{ext}"
    result = dr.render(body, out, _meta_for(did, fm, version, final))
    rel = _vault_rel(out)
    dl.update_note(did, {"doc_version": version, "doc_file": rel, "doc_format": ext})
    return {"version": version, "file": rel, "path": str(out), "render": result}


def _pdf_for(did: str, version: int, source: Path) -> dict[str, Any]:
    from media import office_convert

    dl = _facade()
    pdf = source.with_suffix(".pdf")
    result = office_convert.convert(source, pdf, embed_fonts=True)
    if result.get("ok"):
        dl.update_note(did, {"pdf_file": _vault_rel(pdf)})
    return result

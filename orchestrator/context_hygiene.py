"""Context hygiene for the agent tool loops.

Two small defences borrowed from OpenWorker (coworker/compaction.py and its
secret handling), rebuilt to fit Apex's loops in agent_executor.py:

  compact_messages()  When a long tool loop's outbound history grows past a
                      token trigger, old tool-result bodies are replaced by a
                      short stub. Recent turns, every user message and every
                      assistant message are kept, so tool_use / tool_result
                      pairing stays valid for both providers. No LLM call: it
                      is deterministic and free, in line with token_optimizer.
  redact_secrets()    Tool output is untrusted and may carry keys read from a
                      file, an env dump or a page. They are masked before the
                      text goes back to a cloud model.

Neither changes any stored record; only what is sent to the model.
"""

from __future__ import annotations

import os
import re
from typing import Any

DEFAULT_TRIGGER_TOKENS = int(os.getenv("APEX_COMPACT_TRIGGER_TOKENS", "60000"))
KEEP_RECENT_MESSAGES = 6
STUB_PREVIEW_CHARS = 160

_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/\-]{20,}=*"),
]
_KV_SECRET = re.compile(
    r"""(?ix)\b([A-Za-z0-9_]*(?:api[_-]?key|secret|token|password|passwd)[A-Za-z0-9_]*)
        (\s*[:=]\s*)(["']?)([^\s"',;]{8,})\3""")


def redact_secrets(text: str) -> str:
    """Mask credential-shaped strings. Non-strings pass through untouched."""
    if not isinstance(text, str) or not text:
        return text
    for pat in _SECRET_PATTERNS:
        text = pat.sub(lambda m: (m.group(1) if m.lastindex else "") + "[REDACTED]", text)
    return _KV_SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTED]{m.group(3)}", text)


def _content_chars(content: Any) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(_content_chars(c) for c in content)
    if isinstance(content, dict):
        return sum(_content_chars(v) for v in content.values())
    text = getattr(content, "text", None)  # SDK blocks
    if isinstance(text, str):
        return len(text)
    return len(str(getattr(content, "input", "") or ""))


def estimate_tokens(messages: list) -> int:
    """Rough size: four characters per token. Good enough for a trigger."""
    total = 0
    for m in messages:
        if isinstance(m, dict):
            total += _content_chars(m.get("content")) + _content_chars(m.get("tool_calls") or [])
        else:
            total += _content_chars(m)
    return total // 4


def _stub(text: str) -> str:
    text = text if isinstance(text, str) else str(text)
    if len(text) <= STUB_PREVIEW_CHARS * 2:
        return text
    preview = text[:STUB_PREVIEW_CHARS].replace("\n", " ")
    return f"[earlier tool result trimmed to save context: {len(text)} chars. Starts: {preview}]"


def compact_messages(messages: list, trigger_tokens: int | None = None,
                     keep_recent: int = KEEP_RECENT_MESSAGES) -> list:
    """Return messages with old tool results stubbed once history passes the trigger.

    Returns the same list object when nothing needs doing. Never drops or
    reorders a message, so every tool_call/tool_use keeps its result.
    """
    trigger = DEFAULT_TRIGGER_TOKENS if trigger_tokens is None else trigger_tokens
    if len(messages) <= keep_recent + 1 or estimate_tokens(messages) <= trigger:
        return messages
    cut = len(messages) - keep_recent
    out: list = []
    for i, m in enumerate(messages):
        if i >= cut or not isinstance(m, dict):
            out.append(m)
            continue
        if m.get("role") == "tool" and isinstance(m.get("content"), str):  # OpenAI shape
            out.append({**m, "content": _stub(m["content"])})
        elif m.get("role") == "user" and isinstance(m.get("content"), list):  # Anthropic shape
            blocks = []
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result" and isinstance(b.get("content"), str):
                    b = {**b, "content": _stub(b["content"])}
                blocks.append(b)
            out.append({**m, "content": blocks})
        else:
            out.append(m)
    return out

"""
Cross-encoder Reranker
======================
Reranks retrieved chunks by relevance to the query with
cross-encoder/ms-marco-MiniLM-L-6-v2.

Two ways to run it, tried in this order:
  1. sentence-transformers (needs torch), when installed.
  2. ONNX Runtime with the model's ONNX export and tokenizer.json in
     RERANKER_ONNX_DIR (default data/models/ms-marco-MiniLM-L-6-v2). No torch.
     Added 30 Nov 2026: wijerco had never run a reranker, because
     sentence-transformers and torch were not installed there.
     deploy/reranker_setup.py downloads the two files.

With neither, the original order is kept. If the model is not there yet, it
is looked for again every RERANKER_RETRY_SEC, so files downloaded after start
are picked up without a restart.

Usage:
    from rag.reranker import rerank

    ranked = rerank(query="machine learning in education", chunks=[...], top_k=5)
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CROSS_ENCODER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
_ROOT = Path(__file__).resolve().parent.parent
ONNX_DIR = Path(os.getenv("RERANKER_ONNX_DIR", str(_ROOT / "data" / "models" / "ms-marco-MiniLM-L-6-v2")))
RETRY_SEC = float(os.getenv("RERANKER_RETRY_SEC", "300"))
MAX_LENGTH = int(os.getenv("RERANKER_MAX_LENGTH", "512"))

_encoder = None
_encoder_loaded = False
_backend = "none"
_checked_at = 0.0


class OnnxCrossEncoder:
    """The cross-encoder through ONNX Runtime and the tokenizers library."""

    def __init__(self, model_dir: Path):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model = next((p for p in (model_dir / "model.onnx", model_dir / "onnx" / "model.onnx") if p.exists()), None)
        if model is None or not (model_dir / "tokenizer.json").exists():
            raise FileNotFoundError(f"model.onnx and tokenizer.json not found in {model_dir}")
        self._np = np
        self.session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}
        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=MAX_LENGTH)
        self.tokenizer.enable_padding()

    def predict(self, pairs: list[tuple[str, str]], show_progress_bar: bool = False, batch_size: int = 32):
        np = self._np
        out: list[float] = []
        for i in range(0, len(pairs), batch_size):
            enc = self.tokenizer.encode_batch(list(pairs[i:i + batch_size]))
            feed = {
                "input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
            }
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
            logits = self.session.run(None, feed)[0]
            logits = np.asarray(logits)
            out.extend(float(x) for x in (logits[:, 0] if logits.ndim == 2 else logits))
        return out


def _load_encoder():
    global _encoder, _encoder_loaded, _backend, _checked_at
    if _encoder_loaded and (_encoder is not None or time.monotonic() - _checked_at < RETRY_SEC):
        return _encoder
    _checked_at = time.monotonic()
    _encoder_loaded = True
    try:
        from sentence_transformers import CrossEncoder
        _encoder = CrossEncoder(_CROSS_ENCODER_MODEL)
        _backend = "sentence-transformers"
        logger.info(f"[reranker] Loaded {_CROSS_ENCODER_MODEL} (sentence-transformers)")
        return _encoder
    except Exception as exc:
        st_error = exc
    try:
        _encoder = OnnxCrossEncoder(ONNX_DIR)
        _backend = "onnx"
        logger.info(f"[reranker] Loaded {_CROSS_ENCODER_MODEL} (ONNX Runtime, {ONNX_DIR})")
    except Exception as exc:
        _encoder = None
        _backend = "none"
        logger.warning(f"[reranker] Could not load cross-encoder: {st_error}; ONNX: {exc}. Falling back to original order.")
    return _encoder


def status() -> dict[str, Any]:
    """Which reranker runs in this process."""
    _load_encoder()
    return {"backend": _backend, "model": _CROSS_ENCODER_MODEL, "onnx_dir": str(ONNX_DIR)}


def rerank(
    query:  str,
    chunks: list[dict[str, Any]],
    top_k:  int = 5,
) -> list[dict[str, Any]]:
    """
    Rerank chunks by cross-encoder score. Returns up to top_k best chunks.

    Each chunk dict must have a 'text' key.
    A '_rerank_score' key is added to each returned chunk.
    """
    if not chunks:
        return chunks

    encoder = _load_encoder()
    if encoder is None:
        return chunks[:top_k]

    texts = [c.get("text", "") for c in chunks]
    pairs = [(query, t) for t in texts]

    try:
        scores = encoder.predict(pairs, show_progress_bar=False)
    except Exception as exc:
        logger.error(f"[reranker] Prediction failed: {exc}")
        return chunks[:top_k]

    scored = sorted(zip(scores, chunks), key=lambda x: x[0], reverse=True)
    result = []
    for score, chunk in scored[:top_k]:
        chunk = dict(chunk)
        chunk["_rerank_score"] = float(score)
        result.append(chunk)

    return result

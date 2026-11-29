"""Download the reranker for ONNX Runtime and check it works (30 Nov 2026).

wijerco has onnxruntime, tokenizers and huggingface_hub but not torch, so the
cross-encoder runs from its ONNX export. This fetches model.onnx and
tokenizer.json into data/models/ms-marco-MiniLM-L-6-v2 (about 90 MB), then
scores one relevant and one unrelated passage. Run from the repo folder:
    .venv\\Scripts\\python.exe deploy\\reranker_setup.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SOURCES = [
    ("cross-encoder/ms-marco-MiniLM-L-6-v2", "onnx/model.onnx"),
    ("Xenova/ms-marco-MiniLM-L-6-v2", "onnx/model.onnx"),
]


def main() -> int:
    from huggingface_hub import hf_hub_download
    from rag import reranker

    dest = reranker.ONNX_DIR
    dest.mkdir(parents=True, exist_ok=True)
    if not ((dest / "model.onnx").exists() and (dest / "tokenizer.json").exists()):
        last = None
        for repo, onnx_file in SOURCES:
            try:
                tmp = dest / "_download"
                m = hf_hub_download(repo, onnx_file, local_dir=str(tmp))
                t = hf_hub_download(repo, "tokenizer.json", local_dir=str(tmp))
                shutil.copyfile(m, dest / "model.onnx")
                shutil.copyfile(t, dest / "tokenizer.json")
                shutil.rmtree(tmp, ignore_errors=True)
                print(f"downloaded from {repo}: model.onnx {(dest / 'model.onnx').stat().st_size // 1_000_000} MB")
                break
            except Exception as exc:  # noqa: BLE001
                last = exc
                print(f"could not download from {repo}: {type(exc).__name__}: {str(exc)[:160]}")
        else:
            print(f"FAILED: no source worked ({last})")
            return 1
    else:
        print(f"already present in {dest}")

    enc = reranker.OnnxCrossEncoder(dest)
    q = "How much client time does the Diagnostic Sprint require?"
    good = "Client time required: 4-6 hours total. Timeline: 2 weeks active delivery."
    bad = "Aaron is based in Melbourne and enjoys cricket."
    s_good, s_bad = enc.predict([(q, good), (q, bad)])
    ok = s_good > s_bad
    print(f"{'PASS' if ok else 'FAIL'} relevant {s_good:.2f} vs unrelated {s_bad:.2f}")
    reranker._encoder_loaded = False
    print("reranker in this process:", reranker.status())
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

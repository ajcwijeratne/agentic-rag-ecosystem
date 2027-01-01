"""Run the memory golden questions on this machine.

    python scripts/memory_golden.py

Every store (project memory, records, the Guard ledger, the semantic store) is
pointed at a temporary folder first, so the run reads and writes nothing live.
Exit code 0 means every question passed.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="memory-golden-") as tmp:
        os.environ.update({
            "MEMORY_GOLDEN_ISOLATED": "1",
            "MEDIA_DB_PATH": str(Path(tmp) / "media.db"),
            "RECORDS_DB_PATH": str(Path(tmp) / "records.db"),
            "LEDGER_DB_PATH": str(Path(tmp) / "ledger.db"),
            "CONSOLIDATION_STATE_PATH": str(Path(tmp) / "consolidation.json"),
        })
        for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            os.environ.pop(var, None)
        sys.path.insert(0, str(ROOT))
        from harness.memory_golden import main as run

        return run()


if __name__ == "__main__":
    raise SystemExit(main())

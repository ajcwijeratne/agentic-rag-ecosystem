"""Remove nested copies of the production record from stored stages.

Records written before 13 Dec 2026 hold the whole record again inside each
stage (see production._own_part). New stages are stored once; this cleans the
old ones. Run it on the machine that holds data/media.db (wijerco), from the
repo folder, with the services running or stopped:

    .venv\\Scripts\\python.exe scripts\\compact_productions.py           (dry run, changes nothing)
    .venv\\Scripts\\python.exe scripts\\compact_productions.py --apply   (writes the smaller stages)

The nightly backup holds data/media.db, so the old form can be restored.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from orchestrator import production  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write the compacted stages")
    args = parser.parse_args()

    total_before = total_after = 0
    for prod in production.list_productions(limit=1000):
        report = production.compact_production(prod["production_id"], apply=args.apply)
        total_before += report["bytes_before"]
        total_after += report["bytes_after"]
        if report["slices"]:
            print(json.dumps(report, ensure_ascii=False))
    verb = "Wrote" if args.apply else "Would write"
    print(f"{verb} {total_after:,} bytes of stage data in place of {total_before:,}.")
    if not args.apply:
        print("Dry run. Nothing changed. Add --apply to write.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

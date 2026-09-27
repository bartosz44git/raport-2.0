"""CLI: python -m app.fixtures --refresh

Pulls live temperature-market descriptions from Gamma and rewrites
tests/fixtures/descriptions.json with REAL descriptions. For each fetched
market it stores the parser's current output as `parsed_snapshot` for human
review; promote reviewed snapshots to `expected` to make them assertions.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from market.discovery import discover

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "descriptions.json"


def run_refresh() -> int:
    rows = asyncio.run(discover())
    if len(rows) < 5:
        print(f"Only {len(rows)} live temperature markets found — need ≥5 for fixtures. Aborting without overwrite.")
        return 1
    fixtures = {
        "provenance": "LIVE — fetched from gamma-api.polymarket.com by `python -m app.fixtures --refresh`",
        "cases": [
            {
                "name": f"live_{r['market_id']}",
                "question": r["question"],
                "description": r["description"],
                "outcome": " ".join(str(o) for o in (r["outcomes"] or [])),
                "end_date_hint": r["end_date_utc"],
                "parsed_snapshot": {
                    "ok": not r["unparseable"],
                    "rules": r["rules"],
                    "unparseable_reasons": r["unparseable_reasons"],
                },
                "expected": None,
            }
            for r in rows
        ],
    }
    FIXTURE_PATH.write_text(json.dumps(fixtures, indent=2, ensure_ascii=False))
    print(f"Wrote {len(rows)} live fixtures to {FIXTURE_PATH}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="app.fixtures")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    if args.refresh:
        return run_refresh()
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())

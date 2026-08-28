"""CLI: python -m app.scan --discover

Fetches live temperature markets (Gamma + CLOB), parses rules, stores
immutable snapshots in SQLite and prints a summary. No stubs: with no
network/API access this command fails loudly.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from database.db import connect, insert_market_snapshot
from market.discovery import discover


def _fmt(v, width: int) -> str:
    s = "-" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))
    return s[:width].ljust(width)


def run_discover() -> int:
    rows = asyncio.run(discover())
    conn = connect()
    for row in rows:
        insert_market_snapshot(conn, row)
    conn.close()

    if not rows:
        print("No active temperature markets found for KNYC/KMDW/KORD/KLAX/KMIA on Gamma right now.")
        return 0

    print(f"Discovered {len(rows)} temperature market(s); snapshots stored in SQLite.\n")
    header = (
        _fmt("market_id", 12) + _fmt("station", 8) + _fmt("bucket", 22)
        + _fmt("bid", 8) + _fmt("ask", 8) + _fmt("spread", 8)
        + _fmt("liq", 10) + _fmt("vol", 10) + _fmt("status", 12) + "question"
    )
    print(header)
    print("-" * len(header))
    for r in rows:
        rules = r["rules"]
        if rules:
            b = rules["bucket"]
            bucket = f"{b['kind']}[{b.get('lower')},{b.get('upper')}]{rules['unit']}"
            station = rules["station"]
            status = "OK" if r["within_horizon"] else "OUT_OF_HORIZON"
        else:
            bucket, station, status = "-", "-", "UNPARSEABLE"
        print(
            _fmt(r["market_id"], 12) + _fmt(station, 8) + _fmt(bucket, 22)
            + _fmt(r["best_bid"], 8) + _fmt(r["best_ask"], 8) + _fmt(r["spread"], 8)
            + _fmt(r["liquidity"], 10) + _fmt(r["volume"], 10) + _fmt(status, 12)
            + (r["question"] or "")[:60]
        )
    unparseable = [r for r in rows if r["unparseable"]]
    if unparseable:
        print(f"\nUNPARSEABLE ({len(unparseable)}) — excluded from trading:")
        for r in unparseable:
            print(f"  {r['market_id']}: {r['question'][:70]}")
            for reason in r["unparseable_reasons"]:
                print(f"      - {reason}")

    print("\nRaw JSON of first market:")
    print(json.dumps(rows[0], indent=2, ensure_ascii=False)[:4000])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="app.scan")
    ap.add_argument("--discover", action="store_true", help="discover live temperature markets")
    args = ap.parse_args()
    if args.discover:
        return run_discover()
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())

"""CLI: python -m app.loop [--cycles N] [--max-markets N] [--sleep-s N]

Runs the live event-driven loop (monitoring/loop.py) for a bounded number of
cycles — a real, live demonstration that the three independently-cadenced
subsystems (observations, model-run detection, order-book refresh) and the
full signal -> risk -> paper-order pipeline work end to end on live data.
Unbounded operation is the same loop with --cycles omitted.
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from monitoring.loop import EventLoop


async def run(cycles: int, max_markets: int, sleep_s: int) -> int:
    loop = EventLoop(max_markets=max_markets)
    try:
        for i in range(cycles):
            report = await loop.run_cycle()
            dur = (report.finished_at_utc - report.started_at_utc).total_seconds()
            print(f"\n{'=' * 70}\nCYCLE {report.cycle_no}  started={report.started_at_utc.isoformat()}  duration={dur:.1f}s\n{'=' * 70}")
            print(f"  markets evaluated: {report.markets_evaluated}")
            print(f"  stations observed this cycle: {report.stations_observed or '(none due yet)'}")
            print(f"  new model runs detected: {report.new_runs_detected or 'none'}")
            print(f"  signals fired: S1={report.s1_signals_fired} S2={report.s2_signals_fired} S3={report.s3_signals_fired}")
            print(f"  paper orders placed: {report.orders_placed}")
            print(f"  orders filled this cycle: {report.orders_filled_this_cycle}, expired: {report.orders_expired_this_cycle}")
            print(f"  settlements this cycle: {report.settlements_this_cycle}")
            print(f"  risk: bankroll=${loop.risk.current_bankroll:.2f} exposure=${loop.risk.open_exposure_usdc:.2f} kill_switch={loop.risk.kill_switch_triggered}")
            if i < cycles - 1:
                print(f"  sleeping {sleep_s}s until next cycle...")
                await asyncio.sleep(sleep_s)
        return 0
    finally:
        await loop.aclose()


def main() -> int:
    ap = argparse.ArgumentParser(prog="app.loop")
    ap.add_argument("--cycles", type=int, default=3, help="number of cycles to run (default 3)")
    ap.add_argument("--max-markets", type=int, default=20, help="cap tradeable markets per cycle for demo speed")
    ap.add_argument("--sleep-s", type=int, default=30, help="seconds to sleep between cycles")
    args = ap.parse_args()
    return asyncio.run(run(args.cycles, args.max_markets, args.sleep_s))


if __name__ == "__main__":
    sys.exit(main())

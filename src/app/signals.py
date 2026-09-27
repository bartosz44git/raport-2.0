"""CLI: python -m app.signals

Runs the live S1/S2/S3 signal engine across every currently tradeable
temperature market (all 4 stations) and prints every market's outcome —
a fired signal, or the explicit reason none fired. No stubs: any
network/API failure raises and is shown, never silently swallowed.
"""
from __future__ import annotations

import asyncio
import sys

from signals.engine import run_signal_scan


def main() -> int:
    result = asyncio.run(run_signal_scan())

    if not result.outcomes:
        print("No tradeable markets found this scan.")
        return 0

    n_s1 = sum(1 for o in result.outcomes if o.s1_signal)
    n_s3 = sum(1 for o in result.outcomes if o.s3_signal)
    print(f"Scanned {len(result.outcomes)} tradeable markets. S1 signals: {n_s1}. S3 signals: {n_s3}.\n")

    for o in result.outcomes:
        print(f"{'=' * 70}\n[{o.station}] {o.market_id}: {o.question}\n{'=' * 70}")
        if o.s1_signal:
            s = o.s1_signal
            print(
                f"  S1 SIGNAL: {s.action} @ {s.price:.3f}  p_model={s.p_model:.4f}  "
                f"edge_gross={s.edge_gross:+.4f}  cost={s.cost:.4f}  edge_net={s.edge_net:+.4f}  "
                f"confidence={s.confidence:.2f}"
            )
            print(f"    reason: {s.reason}")
        else:
            print(f"  S1: {o.s1_note}")

        if o.s3_signal:
            s = o.s3_signal
            print(
                f"  S3 SIGNAL: {s.action} @ {s.price:.3f}  p_model={s.p_model:.4f}  "
                f"edge_gross={s.edge_gross:+.4f}  cost={s.cost:.4f}  edge_net={s.edge_net:+.4f}  "
                f"confidence={s.confidence:.2f}"
            )
            print(f"    reason: {s.reason}")
        else:
            print(f"  S3: {o.s3_note}")

        print(f"  S2: {o.s2_delta_note}")
        print()

    return 0


if __name__ == "__main__":
    sys.exit(main())

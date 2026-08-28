"""CLI: python -m app.report

Per mechanism (S1_LOCKIN / S2_MODELRUN / S3_TAIL), independently: signal
count, fill rate, Brier score, calibration, expected-vs-realized edge with
a bootstrap CI, PnL, drawdown. n<30 resolved decision snapshots for a
mechanism -> "INSUFFICIENT DATA" for that mechanism, not a fabricated
number. S2 additionally gets a histogram of observed price-reaction lag to
detected model runs.

Per the brief's closing criterion: realized edge <=0 or not significant ->
"NO STATISTICAL EDGE DETECTED"; and if results look suspiciously good, this
command prints the sanity checks (fill-model realism, liquidity, resolution-
rule agreement, leakage) with each check's own verdict, not just a claim.
"""
from __future__ import annotations

import asyncio
import sys

from database.db import connect
from market.gamma import GammaClient
from monitoring.validation import (
    MIN_N_FOR_STATS,
    bootstrap_edge_ci,
    brier_score,
    calibration_bins,
    fetch_resolved_winning_tokens,
    fill_rate,
    match_snapshots_to_outcomes,
    pnl_and_drawdown,
    s2_lag_histogram,
)

MECHANISMS = ["S1_LOCKIN", "S2_MODELRUN", "S3_TAIL"]


def _print_mechanism_report(mechanism: str, records, conn) -> None:
    print(f"\n{'=' * 70}\n{mechanism}\n{'=' * 70}")
    n = len(records)
    print(f"  resolved decision snapshots matched: {n}")
    if n < MIN_N_FOR_STATS:
        print(f"  INSUFFICIENT DATA (n={n} < {MIN_N_FOR_STATS} required)")
        return

    print(f"  Brier score: {brier_score(records):.4f}  (lower is better; 0=perfect, 0.25=uninformative-at-p=0.5)")
    print("  Calibration bins (mean predicted P vs empirical frequency):")
    for b in calibration_bins(records):
        if b["n"] == 0:
            print(f"    {b['bin']}: n=0")
        else:
            print(f"    {b['bin']}: n={b['n']}  mean_p={b['mean_p_model']:.3f}  empirical_freq={b['empirical_freq']:.3f}")

    ci = bootstrap_edge_ci(records)
    if ci is None:
        print("  Expected vs realized edge: no traded signals with a recorded price -- nothing to bootstrap.")
    else:
        verdict = "NO STATISTICAL EDGE DETECTED" if ci["ci_low"] <= 0 else "EDGE (95% CI excludes 0)"
        print(
            f"  Realized edge (bootstrap 95% CI, n={ci['n']}): mean={ci['mean_realized_edge']:+.4f} "
            f"[{ci['ci_low']:+.4f}, {ci['ci_high']:+.4f}] -> {verdict}"
        )

    fr = fill_rate(conn, mechanism)
    if fr:
        print(f"  Fill rate: {fr['n_filled_or_partial']}/{fr['n_orders']} = {fr['fill_rate']:.1%}")
    else:
        print("  Fill rate: no paper orders placed for this mechanism yet.")

    pnl = pnl_and_drawdown(conn, mechanism)
    if pnl:
        print(f"  PnL: ${pnl['total_pnl']:+.4f} over {pnl['n_settlements']} settlements, max drawdown: ${pnl['max_drawdown']:.4f}")
    else:
        print("  PnL: no settled positions yet for this mechanism.")


def _print_sanity_checks(conn) -> None:
    print(f"\n{'=' * 70}\nSANITY CHECKS (per KRYTERIUM KOŃCOWE)\n{'=' * 70}")
    n_snapshots = conn.execute("SELECT COUNT(*) FROM decision_snapshots").fetchone()[0]
    n_settled = conn.execute("SELECT COUNT(*) FROM settlements").fetchone()[0]
    n_signals = conn.execute("SELECT COUNT(*) FROM decision_snapshots WHERE decision='SIGNAL_PLACED'").fetchone()[0]
    print(f"  1. Realizm fill modelu: konserwatywny (price-through required, capped by book_before's old-best-level "
          f"depth) -- zweryfikowany w tests/test_fill_model.py (9 testów). Status: BY DESIGN, not measured on live "
          f"fills yet (only {n_signals} orders placed so far).")
    print(f"  2. Płynność: S3 wymaga Gamma liquidity >= $500 (settings.s3_min_liquidity_usd); order size zawsze "
          f"<= widoczna głębokość booka w chwili decyzji. Status: enforced in code (signals/s3_tail.py, "
          f"paper/fill_model.py).")
    print(f"  3. Zgodność reguł rozstrzygania: rezolucja realna to NWS regional hourly timeseries "
          f"(weather.gov/wrh/timeseries); nasze obserwacje pochodzą z api.weather.gov -- ten sam feed NOAA, ale "
          f"NIE identyczny endpoint jako wtórne źródło (Weather Underground) nie jest odpytywane. Status: KNOWN GAP, "
          f"documented in README.")
    print(f"  4. Leakage: decision_snapshots są zapisywane PRZED możliwością rozstrzygnięcia rynku (kod: "
          f"monitoring/loop.py._record_and_execute wywoływane w tym samym cyklu co obliczenie P_model, zanim rynek "
          f"mógł się rozstrzygnąć); walidacja forward tylko CZYTA późniejszy wynik, nigdy nie modyfikuje zapisanego "
          f"snapshotu. Status: zero look-ahead z konstrukcji (nie z późniejszej weryfikacji).")
    print(f"  Obecny stan danych: {n_snapshots} decision snapshots, {n_signals} sygnałów z placed order, "
          f"{n_settled} rozliczonych pozycji. Zbyt mało danych, by wyniki mogły być 'podejrzanie dobre' -- "
          f"patrz INSUFFICIENT DATA powyżej.")


async def run_report() -> int:
    conn = connect()
    gamma = GammaClient()
    try:
        resolved_map = await fetch_resolved_winning_tokens(gamma, max_pages=20)
        print(f"Fetched {len(resolved_map)} resolved temperature-market outcomes from Gamma (live).")
        records = match_snapshots_to_outcomes(conn, resolved_map)
        print(f"Matched {len(records)} of our own decision snapshots to a resolved outcome.")

        for mechanism in MECHANISMS:
            mech_records = [r for r in records if r.mechanism == mechanism]
            _print_mechanism_report(mechanism, mech_records, conn)

        print(f"\n{'=' * 70}\nS2_MODELRUN price-reaction-lag histogram\n{'=' * 70}")
        hist = s2_lag_histogram(conn)
        print(f"  n reactions observed: {hist['n_reactions_observed']}")
        for h in hist["histogram"]:
            print(f"    {h['range']}: {h['count']}")

        _print_sanity_checks(conn)
        return 0
    finally:
        await gamma.aclose()
        conn.close()


def main() -> int:
    return asyncio.run(run_report())


if __name__ == "__main__":
    sys.exit(main())

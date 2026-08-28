"""Forward validation: compare decision_snapshots (written BEFORE a market
could possibly resolve — see monitoring/loop.py) against real resolved
outcomes fetched from Gamma. Zero look-ahead by construction: a snapshot's
stored content can never depend on the outcome, since the outcome did not
exist yet when the row was written; this module only reads snapshots after
the fact and pairs them with a later-fetched resolution.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Optional

import numpy as np

from market.gamma import GammaClient
from market.resolution import extract_resolved_market

MIN_N_FOR_STATS = 30


async def fetch_resolved_winning_tokens(gamma: GammaClient, max_pages: int = 20) -> dict[str, str]:
    """condition_id -> winning token_id, for every resolved temperature
    market Gamma currently reports (any horizon, not just ours)."""
    events = await gamma.discover_resolved_temperature_events(max_pages=max_pages)
    out: dict[str, str] = {}
    for ev in events:
        for mk in ev.get("markets", []):
            rm = extract_resolved_market(ev, mk)
            if rm and rm.condition_id:
                out[rm.condition_id] = rm.winning_token_id
    return out


@dataclass
class MatchedRecord:
    mechanism: str
    market_id: str
    condition_id: str
    p_model: float
    outcome_yes: int
    locked: bool
    action: Optional[str]
    price: Optional[float]
    edge_net: Optional[float]
    order_id: Optional[str]


def match_snapshots_to_outcomes(conn: sqlite3.Connection, resolved_map: dict[str, str]) -> list[MatchedRecord]:
    rows = conn.execute(
        """SELECT mechanism, market_id, condition_id, p_model, locked, action, price, edge_net, order_id
           FROM decision_snapshots WHERE condition_id IS NOT NULL"""
    ).fetchall()
    market_tokens: dict[str, Optional[list]] = {}
    out: list[MatchedRecord] = []
    for mechanism, market_id, condition_id, p_model, locked, action, price, edge_net, order_id in rows:
        if condition_id not in resolved_map:
            continue
        if market_id not in market_tokens:
            r = conn.execute(
                "SELECT token_ids_json FROM market_snapshots WHERE market_id = ? ORDER BY id DESC LIMIT 1",
                (market_id,),
            ).fetchone()
            market_tokens[market_id] = json.loads(r[0]) if r and r[0] else None
        tokens = market_tokens[market_id]
        if not tokens or len(tokens) < 2:
            continue
        yes_token = str(tokens[0])
        winner = resolved_map[condition_id]
        outcome_yes = 1 if winner == yes_token else 0
        out.append(
            MatchedRecord(mechanism, market_id, condition_id, p_model, outcome_yes, bool(locked), action, price, edge_net, order_id)
        )
    return out


def brier_score(records: list[MatchedRecord]) -> Optional[float]:
    if not records:
        return None
    return sum((r.p_model - r.outcome_yes) ** 2 for r in records) / len(records)


def calibration_bins(records: list[MatchedRecord], n_bins: int = 5) -> list[dict]:
    bins: list[list[MatchedRecord]] = [[] for _ in range(n_bins)]
    for r in records:
        idx = min(int(r.p_model * n_bins), n_bins - 1)
        bins[idx].append(r)
    out = []
    for i, b in enumerate(bins):
        entry = {"bin": f"[{i / n_bins:.1f},{(i + 1) / n_bins:.1f})", "n": len(b)}
        if b:
            entry["mean_p_model"] = sum(r.p_model for r in b) / len(b)
            entry["empirical_freq"] = sum(r.outcome_yes for r in b) / len(b)
        else:
            entry["mean_p_model"] = None
            entry["empirical_freq"] = None
        out.append(entry)
    return out


def bootstrap_edge_ci(records: list[MatchedRecord], n_boot: int = 2000, seed: int = 42) -> Optional[dict]:
    """Realized edge per traded signal = outcome-implied payoff minus the
    price actually paid, only for snapshots that had a live signal price."""
    vals = []
    for r in records:
        if r.action is None or r.price is None:
            continue
        realized = (r.outcome_yes - r.price) if r.action == "BUY_YES" else ((1 - r.outcome_yes) - r.price)
        vals.append(realized)
    if not vals:
        return None
    arr = np.array(vals, dtype=float)
    rng = np.random.default_rng(seed)
    boots = np.array([rng.choice(arr, size=len(arr), replace=True).mean() for _ in range(n_boot)])
    boots.sort()
    lo = float(boots[int(0.025 * n_boot)])
    hi = float(boots[min(int(0.975 * n_boot), n_boot - 1)])
    return {"mean_realized_edge": float(arr.mean()), "ci_low": lo, "ci_high": hi, "n": len(vals)}


def pnl_and_drawdown(conn: sqlite3.Connection, mechanism: str) -> Optional[dict]:
    rows = conn.execute(
        """SELECT s.pnl_usdc FROM settlements s JOIN paper_orders o ON o.order_id = s.order_id
           WHERE o.mechanism = ? ORDER BY s.settled_at_utc""",
        (mechanism,),
    ).fetchall()
    if not rows:
        return None
    cum = peak = max_dd = 0.0
    for (pnl,) in rows:
        cum += pnl
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    return {"total_pnl": cum, "max_drawdown": max_dd, "n_settlements": len(rows)}


def fill_rate(conn: sqlite3.Connection, mechanism: str) -> Optional[dict]:
    rows = conn.execute("SELECT status FROM paper_orders WHERE mechanism = ?", (mechanism,)).fetchall()
    if not rows:
        return None
    filled = sum(1 for (s,) in rows if s in ("FILLED", "PARTIALLY_FILLED"))
    return {"n_orders": len(rows), "n_filled_or_partial": filled, "fill_rate": filled / len(rows)}


def s2_lag_histogram(conn: sqlite3.Connection) -> dict:
    bin_edges = (0, 30, 60, 120, 300, 600, float("inf"))
    rows = conn.execute("SELECT lag_seconds FROM model_run_reactions WHERE lag_seconds IS NOT NULL").fetchall()
    lags = [r[0] for r in rows]
    hist = []
    for i in range(len(bin_edges) - 1):
        lo, hi = bin_edges[i], bin_edges[i + 1]
        count = sum(1 for lag in lags if lo <= lag < hi)
        label = f"[{lo:.0f}s,{'inf' if hi == float('inf') else f'{hi:.0f}s'})"
        hist.append({"range": label, "count": count})
    return {"n_reactions_observed": len(lags), "histogram": hist}

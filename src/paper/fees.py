"""Polymarket CLOB trading fees. PAPER ONLY: used to deduct a realistic cost
from simulated fills, never to construct a real order.

The fee SCHEDULE is read live, per market, from CLOB `/markets/{condition_id}`
(`maker_base_fee` / `taker_base_fee`, in basis points) — confirmed live
2026-08-28 to be 1000 bps on every one of our target temperature markets
sampled (KLGA/KORD/KLAX/KMIA, both high and low metric markets).

The fee FORMULA is Polymarket's own, from the official CTFExchange contract
docs (Polymarket/ctf-exchange, docs/Overview.md, "Fees" section):

    baseRate = base_fee_bps / 10000
    usdcFee  = baseRate * min(price, 1 - price) * size

Fees are levied in the OUTPUT asset (proceeds) — outcome tokens when buying,
collateral when selling — to keep the fee symmetric between a token and its
complement. Algebraically this collapses to the same usdcFee formula on both
sides (see docstring math below), so this module always returns a plain USDC
fee regardless of side.
"""
from __future__ import annotations

from market.clob import ClobClient


def compute_fee_usdc(price: float, size: float, base_fee_bps: int) -> float:
    """size is in outcome-token shares. Valid for BUY or SELL of the same
    token — the official formula is symmetric in USDC terms:
      BUY:  fee_tokens = baseRate * min(p,1-p) * (size/price); in USDC that's
            fee_tokens * price == baseRate * min(p,1-p) * size.
      SELL: fee_usdc   = baseRate * min(p,1-p) * size directly.
    Both reduce to the same expression, matching the docs' own point that
    fees must be symmetric between a token and its complement at any price.
    """
    if not (0.0 < price < 1.0):
        return 0.0
    base_rate = base_fee_bps / 10000
    return base_rate * min(price, 1 - price) * size


async def fetch_fee_bps(clob: ClobClient, condition_id: str) -> tuple[int, int]:
    """Live lookup of (maker_base_fee, taker_base_fee) in bps for a market."""
    data = await clob.get_market(condition_id)
    return int(data.get("maker_base_fee", 0)), int(data.get("taker_base_fee", 0))

"""Turns a Signal (Phase 3) into an order-type + size decision: LIMIT (maker,
default) or MARKET (S1 LOCK-IN's LOCKED case only — "certainty matters, not
price"), sized via risk/risk_manager.py. PAPER ONLY.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from risk.risk_manager import RiskManager
from signals.common import Signal


class OrderDecision(BaseModel):
    signal: Signal
    order_type: Literal["LIMIT", "MARKET"]
    size_usdc: float
    blocked: bool
    reason: str


def decide_order(signal: Signal, risk: RiskManager, as_of_utc: datetime) -> OrderDecision:
    locked = bool(signal.extra.get("locked", False)) if signal.mechanism == "S1_LOCKIN" else False
    order_type: Literal["LIMIT", "MARKET"] = "MARKET" if (signal.mechanism == "S1_LOCKIN" and locked) else "LIMIT"

    # Kelly sizing needs the probability of the SIDE actually being bought:
    # signal.p_model is always P(YES); a BUY_NO trade's true win probability
    # is 1 - P(YES), which must be paired with signal.price (the NO price).
    # Mixing P(YES) with the NO price (as an earlier version of this
    # function did) produces a nonsensical, near-always-negative edge and
    # silently zeroes out every BUY_NO position.
    p_side = signal.p_model if signal.action == "BUY_YES" else 1 - signal.p_model

    sizing = risk.size_position(signal.mechanism, locked, p_side, signal.price, as_of_utc)
    return OrderDecision(
        signal=signal, order_type=order_type, size_usdc=sizing.size_usdc, blocked=sizing.blocked, reason=sizing.reason
    )

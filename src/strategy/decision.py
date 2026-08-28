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

    sizing = risk.size_position(signal.mechanism, locked, signal.p_model, signal.price, as_of_utc)
    return OrderDecision(
        signal=signal, order_type=order_type, size_usdc=sizing.size_usdc, blocked=sizing.blocked, reason=sizing.reason
    )

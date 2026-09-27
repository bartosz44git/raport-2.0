"""Paper exchange: order lifecycle, fill polling, expiration, and
settlement PnL. PAPER ONLY — no private keys, no signing, no submission to
any real exchange. Every method here operates purely on live-fetched public
market data (order books, fees) and in-memory/SQLite paper state.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel

from market.clob import OrderBook
from paper.fees import compute_fee_usdc
from paper.fill_model import simulate_limit_fill, simulate_market_fill


class PaperOrder(BaseModel):
    order_id: str
    market_id: str
    condition_id: str
    token_id: str
    mechanism: Literal["S1_LOCKIN", "S2_MODELRUN", "S3_TAIL"]
    side: Literal["BUY", "SELL"] = "BUY"  # signals only ever imply a BUY of the chosen token
    order_type: Literal["LIMIT", "MARKET"]
    limit_price: Optional[float]
    size: float  # requested size, in outcome-token shares
    filled_size: float = 0.0
    avg_fill_price: Optional[float] = None
    fee_paid_usdc: float = 0.0
    status: Literal["OPEN", "PARTIALLY_FILLED", "FILLED", "EXPIRED", "CANCELLED"] = "OPEN"
    placed_at_utc: datetime
    market_end_utc: datetime
    base_fee_bps: int = 0


class Settlement(BaseModel):
    order_id: str
    won: bool
    payout_usdc: float
    cost_usdc: float
    fee_usdc: float
    pnl_usdc: float


def new_limit_order(
    market_id: str,
    condition_id: str,
    token_id: str,
    mechanism: str,
    limit_price: float,
    size: float,
    market_end_utc: datetime,
    base_fee_bps: int,
    placed_at_utc: Optional[datetime] = None,
) -> PaperOrder:
    return PaperOrder(
        order_id=str(uuid.uuid4()),
        market_id=market_id,
        condition_id=condition_id,
        token_id=token_id,
        mechanism=mechanism,
        order_type="LIMIT",
        limit_price=limit_price,
        size=size,
        placed_at_utc=placed_at_utc or datetime.now(timezone.utc),
        market_end_utc=market_end_utc,
        base_fee_bps=base_fee_bps,
    )


def new_market_order(
    market_id: str,
    condition_id: str,
    token_id: str,
    mechanism: str,
    size: float,
    market_end_utc: datetime,
    base_fee_bps: int,
    placed_at_utc: Optional[datetime] = None,
) -> PaperOrder:
    return PaperOrder(
        order_id=str(uuid.uuid4()),
        market_id=market_id,
        condition_id=condition_id,
        token_id=token_id,
        mechanism=mechanism,
        order_type="MARKET",
        limit_price=None,
        size=size,
        placed_at_utc=placed_at_utc or datetime.now(timezone.utc),
        market_end_utc=market_end_utc,
        base_fee_bps=base_fee_bps,
    )


def _apply_fill(order: PaperOrder, fill_size: float, fill_price: float) -> None:
    prior_notional = order.filled_size * (order.avg_fill_price or 0.0)
    new_filled = order.filled_size + fill_size
    order.avg_fill_price = (prior_notional + fill_size * fill_price) / new_filled
    order.filled_size = new_filled
    order.fee_paid_usdc += compute_fee_usdc(fill_price, fill_size, order.base_fee_bps)
    order.status = "FILLED" if order.filled_size >= order.size - 1e-9 else "PARTIALLY_FILLED"


def poll_market_order(order: PaperOrder, book: OrderBook) -> PaperOrder:
    """MARKET orders fill immediately against the current book (S1 LOCKED only)."""
    if order.status in ("FILLED", "EXPIRED", "CANCELLED"):
        return order
    remaining = order.size - order.filled_size
    result = simulate_market_fill(order.side, remaining, book)
    if result.filled:
        _apply_fill(order, result.filled_size, result.avg_price)
    return order


def poll_limit_order(order: PaperOrder, book_before: Optional[OrderBook], book_after: OrderBook, now_utc: datetime) -> PaperOrder:
    """One polling cycle for a resting LIMIT (maker) order: price-through fill
    check, then expiration if the market has ended with size still open."""
    if order.status in ("FILLED", "EXPIRED", "CANCELLED"):
        return order
    remaining = order.size - order.filled_size
    result = simulate_limit_fill(order.side, order.limit_price, remaining, book_before, book_after)
    if result.filled:
        _apply_fill(order, result.filled_size, result.avg_price)
    if order.status not in ("FILLED",) and now_utc >= order.market_end_utc:
        order.status = "EXPIRED"
    return order


def settle(order: PaperOrder, winning_token_id: str) -> Settlement:
    """Settlement after market resolution. Winning outcome tokens redeem for
    $1 each via the CTF contract directly (not a CLOB trade), so no exit fee
    applies here — only the entry fee already charged on fill."""
    won = order.token_id == winning_token_id
    payout = order.filled_size * (1.0 if won else 0.0)
    cost = order.filled_size * (order.avg_fill_price or 0.0)
    pnl = payout - cost - order.fee_paid_usdc
    return Settlement(
        order_id=order.order_id, won=won, payout_usdc=payout, cost_usdc=cost, fee_usdc=order.fee_paid_usdc, pnl_usdc=pnl
    )

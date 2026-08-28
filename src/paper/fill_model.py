"""Conservative fill simulation for paper LIMIT (maker) and MARKET orders.
PAPER ONLY: this never touches a real order book.

LIMIT (maker) fill rule — "price-through, never a mere touch":
A resting maker order fills at its OWN limit price (that is what being the
maker means — you do not chase the taker's price). Because we only observe
periodic order-book snapshots, not a trade tape, we cannot know exactly how
much traded against our specific resting order. Two conservative, documented
choices are made here:

1. A price-through event is only recognized as a CHANGE between two
   snapshots: `book_before`'s touch must NOT already have been past our
   limit price, and `book_after`'s touch must be. This stops a book that is
   simply still sitting beyond our price from re-triggering a fill on every
   later poll — without it, an unchanged crossed state would look like a
   fresh sweep forever.
2. The fill size is capped by the size that was quoted at `book_before`'s
   OLD best level on the crossed side — the standard simplifying assumption
   that a discrete price level cannot be skipped past without its full
   displayed size trading first. This is a real, observed number, not a
   guess at our exact queue position (which no snapshot-only feed can know).

MARKET (taker) fill rule — S1 LOCK-IN's LOCKED case only, per the brief
("gdzie liczy się pewność, nie cena"): walks the CURRENT book from the best
price outward, filling at each level's own price, until the order size is
filled or the book is exhausted.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel

from market.clob import OrderBook


class FillResult(BaseModel):
    filled_size: float
    avg_price: float
    filled: bool


def simulate_market_fill(side: Literal["BUY", "SELL"], remaining_size: float, book: OrderBook) -> FillResult:
    levels = book.asks if side == "BUY" else book.bids
    filled = 0.0
    notional = 0.0
    for lv in levels:
        take = min(lv.size, remaining_size - filled)
        if take <= 0:
            break
        filled += take
        notional += take * lv.price
        if filled >= remaining_size:
            break
    if filled <= 0:
        return FillResult(filled_size=0.0, avg_price=0.0, filled=False)
    return FillResult(filled_size=filled, avg_price=notional / filled, filled=True)


def simulate_limit_fill(
    side: Literal["BUY", "SELL"],
    limit_price: float,
    remaining_size: float,
    book_before: Optional[OrderBook],
    book_after: OrderBook,
) -> FillResult:
    if book_before is None:
        # No prior snapshot to detect a *move* through our price against --
        # a single static snapshot can never prove a price-through happened.
        return FillResult(filled_size=0.0, avg_price=limit_price, filled=False)

    if side == "BUY":
        already_through = book_before.best_ask is not None and book_before.best_ask < limit_price
        price_through = (
            not already_through and book_after.best_ask is not None and book_after.best_ask < limit_price
        )
        depth_available = book_before.asks[0].size if book_before.asks else 0.0
    else:
        already_through = book_before.best_bid is not None and book_before.best_bid > limit_price
        price_through = (
            not already_through and book_after.best_bid is not None and book_after.best_bid > limit_price
        )
        depth_available = book_before.bids[0].size if book_before.bids else 0.0

    if not price_through:
        return FillResult(filled_size=0.0, avg_price=limit_price, filled=False)

    fill_size = min(remaining_size, depth_available)
    if fill_size <= 0:
        return FillResult(filled_size=0.0, avg_price=limit_price, filled=False)
    return FillResult(filled_size=fill_size, avg_price=limit_price, filled=True)

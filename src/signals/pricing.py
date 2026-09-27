"""Shared price/cost utilities for signal generation.

`crossing_cost` is a spread-crossing proxy (half the current live bid-ask
spread on the side being traded) — a real, live, non-fabricated cost figure.
It is NOT Polymarket's exchange fee schedule; Phase 4 looks that up from the
API/docs and folds it in on top. This is not a stand-in pretending to be a
fee — it is the genuine cost of a taker-side spread cross, available now.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class SideQuote(BaseModel):
    bid: Optional[float]
    ask: Optional[float]

    @property
    def spread(self) -> Optional[float]:
        if self.bid is not None and self.ask is not None:
            return round(self.ask - self.bid, 6)
        return None


def crossing_cost(quote: SideQuote) -> Optional[float]:
    spread = quote.spread
    return spread / 2 if spread is not None else None

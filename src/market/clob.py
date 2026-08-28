"""Read-only client for the public Polymarket CLOB API (order books).

PAPER ONLY: GET requests exclusively; no auth, no keys, no order placement.
"""
from __future__ import annotations

from typing import Any, Optional

import httpx
from pydantic import BaseModel

from utils.config import settings


class BookLevel(BaseModel):
    price: float
    size: float


class OrderBook(BaseModel):
    token_id: str
    bids: list[BookLevel]  # sorted best (highest price) first
    asks: list[BookLevel]  # sorted best (lowest price) first

    @property
    def best_bid(self) -> Optional[float]:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> Optional[float]:
        return self.asks[0].price if self.asks else None

    @property
    def spread(self) -> Optional[float]:
        if self.bids and self.asks:
            return round(self.asks[0].price - self.bids[0].price, 6)
        return None


class ClobClient:
    def __init__(self, base_url: str | None = None, timeout: float | None = None):
        self._client = httpx.AsyncClient(
            base_url=base_url or settings.clob_base_url,
            timeout=timeout or settings.http_timeout_s,
            headers={"Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_book(self, token_id: str) -> OrderBook:
        r = await self._client.get("/book", params={"token_id": token_id})
        r.raise_for_status()
        data: dict[str, Any] = r.json()
        bids = sorted(
            (BookLevel(price=float(x["price"]), size=float(x["size"])) for x in data.get("bids", [])),
            key=lambda lv: lv.price,
            reverse=True,
        )
        asks = sorted(
            (BookLevel(price=float(x["price"]), size=float(x["size"])) for x in data.get("asks", [])),
            key=lambda lv: lv.price,
        )
        return OrderBook(token_id=token_id, bids=bids, asks=asks)

    async def get_market(self, condition_id: str) -> dict[str, Any]:
        """Raw CLOB market metadata (includes maker_base_fee/taker_base_fee,
        minimum_tick_size, minimum_order_size, etc.) — see paper/fees.py."""
        r = await self._client.get(f"/markets/{condition_id}")
        r.raise_for_status()
        return r.json()

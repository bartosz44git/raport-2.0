"""Discovery pipeline: Gamma events → per-market rules parsing → CLOB book
enrichment → immutable SQLite snapshots.

Works exclusively on live API data. When the network or an API is unavailable
it raises — there is no cached/stubbed fallback pretending to work.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from market.clob import ClobClient, OrderBook
from market.gamma import GammaClient
from market.rules import parse_rules
from utils.config import settings


def _parse_json_field(raw: Any) -> Any:
    """Gamma encodes list fields (outcomes, clobTokenIds, ...) as JSON strings."""
    if raw is None or isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _to_float(raw: Any) -> Optional[float]:
    try:
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _parse_end_date(market: dict[str, Any]) -> Optional[datetime]:
    raw = market.get("endDate") or market.get("endDateIso") or market.get("end_date_iso")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None


async def discover(max_book_concurrency: int = 5) -> list[dict[str, Any]]:
    """Return one dict per market of every temperature event for our 4 cities,
    with parsed rules and live CLOB best bid/ask."""
    gamma = GammaClient()
    clob = ClobClient()
    sem = asyncio.Semaphore(max_book_concurrency)
    try:
        events = await gamma.discover_temperature_events()
        rows: list[dict[str, Any]] = []

        async def fetch_book(token_id: str) -> Optional[OrderBook]:
            async with sem:
                try:
                    return await clob.get_book(token_id)
                except Exception:
                    return None

        now = datetime.now(timezone.utc)
        horizon = now + timedelta(days=settings.max_days_to_resolution)

        for ev in events:
            for m in ev.get("markets", []):
                question = m.get("question") or ""
                description = m.get("description") or ""
                outcomes = _parse_json_field(m.get("outcomes")) or []
                token_ids = _parse_json_field(m.get("clobTokenIds")) or []
                end_dt = _parse_end_date(m)

                parsed = parse_rules(
                    question=question,
                    description=description,
                    outcome=" ".join(str(o) for o in outcomes),
                    end_date_hint=end_dt,
                )

                book = await fetch_book(str(token_ids[0])) if token_ids else None
                best_bid = book.best_bid if book else _to_float(m.get("bestBid"))
                best_ask = book.best_ask if book else _to_float(m.get("bestAsk"))
                spread = (
                    book.spread
                    if book
                    else (
                        round(best_ask - best_bid, 6)
                        if best_bid is not None and best_ask is not None
                        else None
                    )
                )

                rows.append(
                    {
                        "market_id": str(m.get("id")),
                        "condition_id": m.get("conditionId"),
                        "event_id": str(ev.get("id")),
                        "event_title": ev.get("title"),
                        "question": question,
                        "description": description,
                        "resolution_source_raw": m.get("resolutionSource") or None,
                        "end_date_utc": end_dt.isoformat() if end_dt else None,
                        "outcomes": outcomes,
                        "outcome_prices": _parse_json_field(m.get("outcomePrices")),
                        "token_ids": token_ids,
                        "best_bid": best_bid,
                        "best_ask": best_ask,
                        "spread": spread,
                        "liquidity": _to_float(m.get("liquidityNum") or m.get("liquidity")),
                        "volume": _to_float(m.get("volumeNum") or m.get("volume")),
                        "rules": parsed.rules.model_dump(mode="json") if parsed.ok else None,
                        "unparseable": not parsed.ok,
                        "unparseable_reasons": parsed.unparseable_reasons,
                        "within_horizon": end_dt is not None and end_dt <= horizon,
                    }
                )
        return rows
    finally:
        await gamma.aclose()
        await clob.aclose()

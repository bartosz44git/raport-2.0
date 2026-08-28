"""Resolved-market outcome extraction, for forward validation.

`outcomePrices` on a resolved Gamma market is `["1","0"]` / `["0","1"]` (the
winner priced at 1, the loser at 0) — confirmed live 2026-08-28 against real
resolved markets (e.g. "Highest temperature in NYC on August 27?").
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel

from market.discovery import _parse_end_date, _parse_json_field
from market.rules import MarketRules, parse_rules


class ResolvedMarket(BaseModel):
    market_id: str
    condition_id: Optional[str]
    question: str
    winning_token_id: str
    losing_token_id: Optional[str]
    rules: Optional[MarketRules]
    unparseable: bool


def extract_resolved_market(event: dict[str, Any], market: dict[str, Any]) -> Optional[ResolvedMarket]:
    outcomes = _parse_json_field(market.get("outcomes")) or []
    outcome_prices = _parse_json_field(market.get("outcomePrices"))
    token_ids = _parse_json_field(market.get("clobTokenIds")) or []
    if not outcome_prices or not token_ids or len(outcome_prices) != len(token_ids):
        return None

    prices = [float(p) for p in outcome_prices]
    if not any(p >= 0.99 for p in prices):
        return None  # not actually decided (e.g. still 0.5/0.5) -- skip
    winner_idx = max(range(len(prices)), key=lambda i: prices[i])
    winning_token_id = str(token_ids[winner_idx])
    losing_token_id = str(token_ids[1 - winner_idx]) if len(token_ids) == 2 else None

    question = market.get("question") or ""
    description = market.get("description") or ""
    end_dt = _parse_end_date(market)
    parsed = parse_rules(
        question=question,
        description=description,
        outcome=" ".join(str(o) for o in outcomes),
        end_date_hint=end_dt,
    )
    return ResolvedMarket(
        market_id=str(market.get("id")),
        condition_id=market.get("conditionId"),
        question=question,
        winning_token_id=winning_token_id,
        losing_token_id=losing_token_id,
        rules=parsed.rules if parsed.ok else None,
        unparseable=not parsed.ok,
    )

"""S1 LOCK-IN signal.

Compares the model's bucket probability (model/bucket_probability.py, which
itself reports LOCKED when the currently-observed running extreme already
decides the outcome) against the market's live price on both sides. A
signal fires when the net edge (after the spread-crossing cost proxy)
exceeds the configured threshold on whichever side is favorable.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from market.clob import OrderBook
from market.rules import MarketRules
from model.bucket_probability import BucketProbabilityEstimate, estimate_bucket_probability
from signals.common import Signal
from signals.pricing import SideQuote, crossing_cost
from utils.config import settings
from weather.current_extreme import RunningExtreme
from weather.ensemble import EnsembleFetch


def generate_s1_signal(
    market_id: str,
    condition_id: Optional[str],
    question: str,
    rules: MarketRules,
    running_extreme: Optional[RunningExtreme],
    ensemble_fetch: Optional[EnsembleFetch],
    yes_book: OrderBook,
    no_book: OrderBook,
    as_of_utc: Optional[datetime] = None,
) -> tuple[Optional[Signal], BucketProbabilityEstimate]:
    as_of_utc = as_of_utc or datetime.now(timezone.utc)
    est = estimate_bucket_probability(rules, running_extreme, ensemble_fetch, as_of_utc)
    confidence = 1.0 if est.locked else (est.n_models_used / 4 if est.n_models_used else 0.0)

    best_signal: Optional[Signal] = None
    best_net = settings.signal_min_net_edge

    if yes_book.best_ask is not None:
        cost = crossing_cost(SideQuote(bid=yes_book.best_bid, ask=yes_book.best_ask)) or 0.0
        gross = est.p_model - yes_book.best_ask
        net = gross - cost
        if net > best_net:
            best_net = net
            best_signal = Signal(
                mechanism="S1_LOCKIN",
                market_id=market_id,
                condition_id=condition_id,
                question=question,
                action="BUY_YES",
                p_model=est.p_model,
                price=yes_book.best_ask,
                edge_gross=gross,
                cost=cost,
                edge_net=net,
                confidence=confidence,
                reason=est.reason,
                generated_at_utc=as_of_utc,
                extra={"locked": est.locked, "locked_direction": est.locked_direction},
            )

    if no_book.best_ask is not None:
        cost = crossing_cost(SideQuote(bid=no_book.best_bid, ask=no_book.best_ask)) or 0.0
        gross = (1 - est.p_model) - no_book.best_ask
        net = gross - cost
        if net > best_net:
            best_net = net
            best_signal = Signal(
                mechanism="S1_LOCKIN",
                market_id=market_id,
                condition_id=condition_id,
                question=question,
                action="BUY_NO",
                p_model=est.p_model,
                price=no_book.best_ask,
                edge_gross=gross,
                cost=cost,
                edge_net=net,
                confidence=confidence,
                reason=est.reason,
                generated_at_utc=as_of_utc,
                extra={"locked": est.locked, "locked_direction": est.locked_direction},
            )

    return best_signal, est

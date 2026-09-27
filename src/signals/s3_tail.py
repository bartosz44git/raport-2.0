"""S3 TAIL signal — favorite-longshot bias: when the ensemble considers one
side of a bucket a near-certainty (<2% or >98%) but the opposite side's ask
is still priced meaningfully above zero (>=4c), that side is a candidate buy.
Requires sufficient Gamma-reported liquidity to guard against illiquid quotes.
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

TAIL_PROB = 0.02
MIN_OPPOSITE_ASK = 0.04


def generate_s3_signal(
    market_id: str,
    condition_id: Optional[str],
    question: str,
    rules: MarketRules,
    running_extreme: Optional[RunningExtreme],
    ensemble_fetch: Optional[EnsembleFetch],
    yes_book: OrderBook,
    no_book: OrderBook,
    liquidity_usd: Optional[float],
    as_of_utc: Optional[datetime] = None,
) -> tuple[Optional[Signal], BucketProbabilityEstimate]:
    as_of_utc = as_of_utc or datetime.now(timezone.utc)
    est = estimate_bucket_probability(rules, running_extreme, ensemble_fetch, as_of_utc)
    confidence = est.n_models_used / 4 if est.n_models_used else 0.0

    if liquidity_usd is None or liquidity_usd < settings.s3_min_liquidity_usd:
        return None, est

    # YES is the near-impossible tail, but its ask is still meaningfully priced -> buy NO.
    if (
        est.p_model < TAIL_PROB
        and yes_book.best_ask is not None
        and yes_book.best_ask >= MIN_OPPOSITE_ASK
        and no_book.best_ask is not None
    ):
        cost = crossing_cost(SideQuote(bid=no_book.best_bid, ask=no_book.best_ask)) or 0.0
        gross = (1 - est.p_model) - no_book.best_ask
        net = gross - cost
        if net > settings.signal_min_net_edge:
            return (
                Signal(
                    mechanism="S3_TAIL",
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
                    reason=(
                        f"Tail: P_model(YES)={est.p_model:.4f} < {TAIL_PROB} but YES ask="
                        f"{yes_book.best_ask:.3f} >= {MIN_OPPOSITE_ASK}, liquidity=${liquidity_usd:,.0f}. "
                        + est.reason
                    ),
                    generated_at_utc=as_of_utc,
                    extra={"liquidity_usd": liquidity_usd},
                ),
                est,
            )

    # Symmetric case: NO is the near-impossible tail -> buy YES.
    if (
        est.p_model > 1 - TAIL_PROB
        and no_book.best_ask is not None
        and no_book.best_ask >= MIN_OPPOSITE_ASK
        and yes_book.best_ask is not None
    ):
        cost = crossing_cost(SideQuote(bid=yes_book.best_bid, ask=yes_book.best_ask)) or 0.0
        gross = est.p_model - yes_book.best_ask
        net = gross - cost
        if net > settings.signal_min_net_edge:
            return (
                Signal(
                    mechanism="S3_TAIL",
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
                    reason=(
                        f"Tail (symmetric): P_model(YES)={est.p_model:.4f} > {1 - TAIL_PROB} but NO ask="
                        f"{no_book.best_ask:.3f} >= {MIN_OPPOSITE_ASK}, liquidity=${liquidity_usd:,.0f}. "
                        + est.reason
                    ),
                    generated_at_utc=as_of_utc,
                    extra={"liquidity_usd": liquidity_usd},
                ),
                est,
            )

    return None, est

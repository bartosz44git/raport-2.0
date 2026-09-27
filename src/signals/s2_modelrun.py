"""S2 MODEL-RUN signal — react to a newly published ensemble model run
before the market price has moved.

Requires the caller to supply BOTH the pre-run and post-run EnsembleFetch for
the same station, plus the market price observed at/around the pre-run
fetch. Reconstructing a genuine "price before the run" requires a continuous
price history, which only the Phase 5 live event loop can maintain — this
function is the fully tested, real signal logic that loop calls; it does not
fabricate a price history itself.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from market.clob import OrderBook
from market.rules import MarketRules
from model.bucket_probability import estimate_bucket_probability
from signals.common import Signal
from signals.pricing import SideQuote, crossing_cost
from utils.config import settings
from weather.current_extreme import RunningExtreme
from weather.ensemble import EnsembleFetch


def generate_s2_signal(
    market_id: str,
    condition_id: Optional[str],
    question: str,
    rules: MarketRules,
    running_extreme: Optional[RunningExtreme],
    ensemble_fetch_before: EnsembleFetch,
    ensemble_fetch_after: EnsembleFetch,
    price_before: float,
    price_before_at_utc: datetime,
    yes_book: OrderBook,
    no_book: OrderBook,
    as_of_utc: Optional[datetime] = None,
) -> Optional[Signal]:
    as_of_utc = as_of_utc or datetime.now(timezone.utc)
    est_before = estimate_bucket_probability(rules, running_extreme, ensemble_fetch_before, as_of_utc)
    est_after = estimate_bucket_probability(rules, running_extreme, ensemble_fetch_after, as_of_utc)
    delta = est_after.p_model - est_before.p_model

    if abs(delta) < settings.s2_min_delta:
        return None  # run didn't materially change the distribution

    action = "BUY_YES" if delta > 0 else "BUY_NO"
    book = yes_book if action == "BUY_YES" else no_book
    price_now = book.best_ask
    if price_now is None:
        return None

    price_moved = abs(price_now - price_before) > settings.s2_price_moved_threshold
    if price_moved:
        return None  # market has already reacted -- no informational edge left

    p_side = est_after.p_model if action == "BUY_YES" else 1 - est_after.p_model
    cost = crossing_cost(SideQuote(bid=book.best_bid, ask=price_now)) or 0.0
    gross = p_side - price_now
    net = gross - cost
    if net <= settings.signal_min_net_edge:
        return None

    lag_seconds = (as_of_utc - price_before_at_utc).total_seconds()
    return Signal(
        mechanism="S2_MODELRUN",
        market_id=market_id,
        condition_id=condition_id,
        question=question,
        action=action,
        p_model=est_after.p_model,
        price=price_now,
        edge_gross=gross,
        cost=cost,
        edge_net=net,
        confidence=min(est_before.n_models_used, est_after.n_models_used) / 4,
        reason=(
            f"New model run: P_model {est_before.p_model:.4f} -> {est_after.p_model:.4f} "
            f"(delta={delta:+.4f}), price unchanged since pre-run snapshot ({price_before:.3f} vs "
            f"now {price_now:.3f}), {lag_seconds:.0f}s after the pre-run price snapshot."
        ),
        generated_at_utc=as_of_utc,
        extra={"delta_p": delta, "lag_seconds": lag_seconds},
    )

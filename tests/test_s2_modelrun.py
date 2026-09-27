from datetime import datetime, timezone

from market.clob import BookLevel, OrderBook
from signals.s2_modelrun import generate_s2_signal
from helpers import make_ensemble_fetch, make_rules, make_running_extreme


def book(bid, ask):
    return OrderBook(
        token_id="t",
        bids=[BookLevel(price=bid, size=100)] if bid is not None else [],
        asks=[BookLevel(price=ask, size=100)] if ask is not None else [],
    )


def test_run_delta_significant_and_price_unmoved_fires_signal():
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=25.0, metric="high")  # 77F, well below threshold

    # Before: cool run, nobody hits 90F.
    before = make_ensemble_fetch(
        "KLGA", {"ecmwf": {"01": [28.0], "02": [28.0]}, "gfs": {"01": [28.0], "02": [28.0]}}, hours_utc=[20]
    )
    # After: much hotter run, everybody hits 90F+ (32.2C).
    after = make_ensemble_fetch(
        "KLGA", {"ecmwf": {"01": [33.0], "02": [33.0]}, "gfs": {"01": [33.0], "02": [33.0]}}, hours_utc=[20]
    )

    yes_book = book(bid=0.05, ask=0.08)  # still priced as if the old (cool) run were true
    no_book = book(bid=0.90, ask=0.95)
    price_before_time = datetime(2026, 8, 28, 12, tzinfo=timezone.utc)
    as_of = datetime(2026, 8, 28, 12, 3, tzinfo=timezone.utc)  # 3 minutes later

    signal = generate_s2_signal(
        "m1", "c1", "q", rules, running, before, after,
        price_before=0.08, price_before_at_utc=price_before_time,
        yes_book=yes_book, no_book=no_book, as_of_utc=as_of,
    )
    assert signal is not None
    assert signal.mechanism == "S2_MODELRUN"
    assert signal.action == "BUY_YES"
    assert signal.extra["delta_p"] > 0
    assert signal.extra["lag_seconds"] == 180.0


def test_small_delta_produces_no_signal():
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=25.0, metric="high")
    before = make_ensemble_fetch("KLGA", {"ecmwf": {"01": [28.0]}, "gfs": {"01": [28.0]}}, hours_utc=[20])
    after = make_ensemble_fetch("KLGA", {"ecmwf": {"01": [28.2]}, "gfs": {"01": [28.1]}}, hours_utc=[20])
    yes_book = book(bid=0.05, ask=0.08)
    no_book = book(bid=0.90, ask=0.95)
    signal = generate_s2_signal(
        "m1", "c1", "q", rules, running, before, after,
        price_before=0.08, price_before_at_utc=datetime(2026, 8, 28, 12, tzinfo=timezone.utc),
        yes_book=yes_book, no_book=no_book, as_of_utc=datetime(2026, 8, 28, 12, 3, tzinfo=timezone.utc),
    )
    assert signal is None


def test_price_already_moved_produces_no_signal():
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=25.0, metric="high")
    before = make_ensemble_fetch(
        "KLGA", {"ecmwf": {"01": [28.0], "02": [28.0]}, "gfs": {"01": [28.0], "02": [28.0]}}, hours_utc=[20]
    )
    after = make_ensemble_fetch(
        "KLGA", {"ecmwf": {"01": [33.0], "02": [33.0]}, "gfs": {"01": [33.0], "02": [33.0]}}, hours_utc=[20]
    )
    # Market ALREADY re-priced close to the new fair value -> no informational edge left.
    yes_book = book(bid=0.90, ask=0.94)
    no_book = book(bid=0.05, ask=0.08)
    signal = generate_s2_signal(
        "m1", "c1", "q", rules, running, before, after,
        price_before=0.08, price_before_at_utc=datetime(2026, 8, 28, 12, tzinfo=timezone.utc),
        yes_book=yes_book, no_book=no_book, as_of_utc=datetime(2026, 8, 28, 12, 3, tzinfo=timezone.utc),
    )
    assert signal is None

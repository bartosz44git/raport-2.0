from datetime import datetime, timezone

from market.clob import BookLevel, OrderBook
from signals.s3_tail import generate_s3_signal
from helpers import make_ensemble_fetch, make_rules, make_running_extreme


def book(bid, ask):
    return OrderBook(
        token_id="t",
        bids=[BookLevel(price=bid, size=100)] if bid is not None else [],
        asks=[BookLevel(price=ask, size=100)] if ask is not None else [],
    )


def _far_tail_fetch():
    # threshold_above 90F with running max only 60F and all members forecasting
    # a mild remainder of the day -> P_model(YES) should be ~0.
    return make_ensemble_fetch(
        "KLGA",
        {
            "ecmwf": {"01": [20.0], "02": [21.0]},
            "gfs": {"01": [19.0], "02": [20.0]},
        },
        hours_utc=[20],
    )


def test_overpriced_tail_triggers_buy_no():
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=15.0, metric="high")  # ~59F, nowhere near 90F
    fetch = _far_tail_fetch()
    yes_book = book(bid=0.03, ask=0.06)  # overpriced given true P << 2%
    no_book = book(bid=0.90, ask=0.93)
    signal, est = generate_s3_signal(
        "m1", "c1", "q", rules, running, fetch, yes_book, no_book,
        liquidity_usd=1000.0, as_of_utc=datetime(2026, 8, 28, 16, tzinfo=timezone.utc),
    )
    assert est.p_model < 0.02
    assert signal is not None
    assert signal.action == "BUY_NO"
    assert signal.mechanism == "S3_TAIL"


def test_insufficient_liquidity_blocks_signal():
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=15.0, metric="high")
    fetch = _far_tail_fetch()
    yes_book = book(bid=0.03, ask=0.06)
    no_book = book(bid=0.90, ask=0.93)
    signal, _ = generate_s3_signal(
        "m1", "c1", "q", rules, running, fetch, yes_book, no_book,
        liquidity_usd=10.0,  # below s3_min_liquidity_usd
        as_of_utc=datetime(2026, 8, 28, 16, tzinfo=timezone.utc),
    )
    assert signal is None


def test_fairly_priced_tail_produces_no_signal():
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=15.0, metric="high")
    fetch = _far_tail_fetch()
    yes_book = book(bid=0.005, ask=0.01)  # already cheap, consistent with P_model
    no_book = book(bid=0.98, ask=0.99)
    signal, _ = generate_s3_signal(
        "m1", "c1", "q", rules, running, fetch, yes_book, no_book,
        liquidity_usd=1000.0, as_of_utc=datetime(2026, 8, 28, 16, tzinfo=timezone.utc),
    )
    assert signal is None

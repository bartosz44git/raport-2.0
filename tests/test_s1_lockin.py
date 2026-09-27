from datetime import datetime, timezone

from market.clob import BookLevel, OrderBook
from signals.s1_lockin import generate_s1_signal
from helpers import make_rules, make_running_extreme


def book(bid, ask):
    return OrderBook(
        token_id="t",
        bids=[BookLevel(price=bid, size=100)] if bid is not None else [],
        asks=[BookLevel(price=ask, size=100)] if ask is not None else [],
    )


def test_locked_market_underpriced_yes_fires_buy_yes_signal():
    # LOCKED YES (p_model=1.0), YES ask still only 0.85 -> clear edge to buy YES.
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=32.8, metric="high")  # ~91F, locks the 90F+ bucket
    yes_book = book(bid=0.80, ask=0.85)
    no_book = book(bid=0.10, ask=0.15)
    signal, est = generate_s1_signal(
        "m1", "c1", "Will high be 90F+?", rules, running, None, yes_book, no_book,
        as_of_utc=datetime.now(timezone.utc),
    )
    assert est.locked is True
    assert signal is not None
    assert signal.action == "BUY_YES"
    assert signal.p_model == 1.0
    assert signal.edge_net > 0
    assert signal.confidence == 1.0


def test_locked_market_fairly_priced_produces_no_signal():
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=32.8, metric="high")
    yes_book = book(bid=0.98, ask=0.99)  # already reflects near-certainty
    no_book = book(bid=0.01, ask=0.02)
    signal, est = generate_s1_signal(
        "m1", "c1", "q", rules, running, None, yes_book, no_book, as_of_utc=datetime.now(timezone.utc)
    )
    assert est.locked is True
    assert signal is None


def test_no_book_data_produces_no_signal():
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=32.8, metric="high")
    empty = book(bid=None, ask=None)
    signal, _ = generate_s1_signal(
        "m1", "c1", "q", rules, running, None, empty, empty, as_of_utc=datetime.now(timezone.utc)
    )
    assert signal is None

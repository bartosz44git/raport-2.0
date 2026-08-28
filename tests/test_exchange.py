from datetime import datetime, timedelta, timezone

from market.clob import BookLevel, OrderBook
from paper.exchange import new_limit_order, new_market_order, poll_limit_order, poll_market_order, settle


def book(bids, asks):
    return OrderBook(
        token_id="t",
        bids=[BookLevel(price=p, size=s) for p, s in bids],
        asks=[BookLevel(price=p, size=s) for p, s in asks],
    )


def test_limit_order_expires_unfilled_with_market():
    end = datetime(2026, 8, 28, 20, 0, tzinfo=timezone.utc)
    order = new_limit_order("m1", "c1", "tok", "S1_LOCKIN", limit_price=0.50, size=10, market_end_utc=end, base_fee_bps=1000)
    before = book(bids=[(0.49, 5)], asks=[(0.55, 5)])
    after = book(bids=[(0.49, 5)], asks=[(0.55, 5)])  # never fills
    order = poll_limit_order(order, before, after, now_utc=end + timedelta(minutes=1))
    assert order.status == "EXPIRED"
    assert order.filled_size == 0.0


def test_limit_order_partial_fill_then_expires_for_remainder():
    end = datetime(2026, 8, 28, 20, 0, tzinfo=timezone.utc)
    order = new_limit_order("m1", "c1", "tok", "S1_LOCKIN", limit_price=0.50, size=10, market_end_utc=end, base_fee_bps=1000)
    before = book(bids=[(0.49, 5)], asks=[(0.50, 4)])
    after = book(bids=[(0.47, 5)], asks=[(0.45, 4)])
    order = poll_limit_order(order, before, after, now_utc=datetime(2026, 8, 28, 15, tzinfo=timezone.utc))
    assert order.status == "PARTIALLY_FILLED"
    assert order.filled_size == 4.0

    order = poll_limit_order(order, after, after, now_utc=end + timedelta(minutes=1))
    assert order.status == "EXPIRED"
    assert order.filled_size == 4.0  # partial fill preserved, remainder just stops being open


def test_market_order_fills_immediately_against_book():
    end = datetime(2026, 8, 28, 20, 0, tzinfo=timezone.utc)
    order = new_market_order("m1", "c1", "tok", "S1_LOCKIN", size=10, market_end_utc=end, base_fee_bps=1000)
    b = book(bids=[], asks=[(0.90, 10)])
    order = poll_market_order(order, b)
    assert order.status == "FILLED"
    assert order.filled_size == 10.0
    assert order.avg_fill_price == 0.90
    assert order.fee_paid_usdc > 0


def test_settlement_pnl_winning_position():
    end = datetime(2026, 8, 28, 20, 0, tzinfo=timezone.utc)
    order = new_market_order("m1", "c1", "YES_TOKEN", "S1_LOCKIN", size=10, market_end_utc=end, base_fee_bps=1000)
    order = poll_market_order(order, book(bids=[], asks=[(0.80, 10)]))
    settlement = settle(order, winning_token_id="YES_TOKEN")
    assert settlement.won is True
    assert settlement.payout_usdc == 10.0  # 10 shares * $1
    assert settlement.cost_usdc == 8.0  # 10 * 0.80
    assert settlement.pnl_usdc == 10.0 - 8.0 - settlement.fee_usdc
    assert settlement.pnl_usdc > 0


def test_settlement_pnl_losing_position():
    end = datetime(2026, 8, 28, 20, 0, tzinfo=timezone.utc)
    order = new_market_order("m1", "c1", "YES_TOKEN", "S1_LOCKIN", size=10, market_end_utc=end, base_fee_bps=1000)
    order = poll_market_order(order, book(bids=[], asks=[(0.80, 10)]))
    settlement = settle(order, winning_token_id="NO_TOKEN")  # YES lost
    assert settlement.won is False
    assert settlement.payout_usdc == 0.0
    assert settlement.pnl_usdc == 0.0 - 8.0 - settlement.fee_usdc
    assert settlement.pnl_usdc < 0


def test_settlement_accounts_for_partial_fill_only():
    end = datetime(2026, 8, 28, 20, 0, tzinfo=timezone.utc)
    order = new_limit_order("m1", "c1", "YES_TOKEN", "S3_TAIL", limit_price=0.50, size=10, market_end_utc=end, base_fee_bps=1000)
    before = book(bids=[(0.49, 5)], asks=[(0.50, 3)])
    after = book(bids=[(0.47, 5)], asks=[(0.45, 3)])
    order = poll_limit_order(order, before, after, now_utc=datetime(2026, 8, 28, 15, tzinfo=timezone.utc))
    assert order.filled_size == 3.0
    settlement = settle(order, winning_token_id="YES_TOKEN")
    assert settlement.payout_usdc == 3.0  # only the FILLED size settles, not the requested 10
    assert settlement.cost_usdc == 1.5  # 3 * 0.50

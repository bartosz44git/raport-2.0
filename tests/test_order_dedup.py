from datetime import datetime, timezone

from database.db import connect, has_existing_order, upsert_paper_order
from paper.exchange import new_limit_order


def make_order(status="OPEN"):
    order = new_limit_order(
        "m1", "c1", "tok", "S1_LOCKIN", limit_price=0.5, size=10,
        market_end_utc=datetime(2026, 8, 28, 20, tzinfo=timezone.utc), base_fee_bps=1000,
        placed_at_utc=datetime.now(timezone.utc),
    )
    order.status = status
    return order


def test_no_existing_order_for_fresh_market():
    conn = connect(":memory:")
    assert has_existing_order(conn, "m1", "S1_LOCKIN") is False


def test_open_order_blocks_reentry():
    conn = connect(":memory:")
    upsert_paper_order(conn, make_order(status="OPEN"))
    assert has_existing_order(conn, "m1", "S1_LOCKIN") is True


def test_filled_order_blocks_reentry():
    conn = connect(":memory:")
    upsert_paper_order(conn, make_order(status="FILLED"))
    assert has_existing_order(conn, "m1", "S1_LOCKIN") is True


def test_expired_order_does_not_block_reentry():
    conn = connect(":memory:")
    upsert_paper_order(conn, make_order(status="EXPIRED"))
    assert has_existing_order(conn, "m1", "S1_LOCKIN") is False


def test_different_mechanism_does_not_block():
    conn = connect(":memory:")
    upsert_paper_order(conn, make_order(status="OPEN"))
    assert has_existing_order(conn, "m1", "S3_TAIL") is False


def test_different_market_does_not_block():
    conn = connect(":memory:")
    upsert_paper_order(conn, make_order(status="OPEN"))
    assert has_existing_order(conn, "m2", "S1_LOCKIN") is False

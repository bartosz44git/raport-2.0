from market.clob import BookLevel, OrderBook
from paper.fill_model import simulate_limit_fill, simulate_market_fill


def book(bids, asks):
    return OrderBook(
        token_id="t",
        bids=[BookLevel(price=p, size=s) for p, s in bids],
        asks=[BookLevel(price=p, size=s) for p, s in asks],
    )


def test_price_through_fill_buy():
    # Resting BUY limit at 0.50. Book moves so best ask is now 0.48 (through, not touching).
    before = book(bids=[(0.49, 10)], asks=[(0.50, 20)])
    after = book(bids=[(0.47, 10)], asks=[(0.48, 15)])
    result = simulate_limit_fill("BUY", limit_price=0.50, remaining_size=10, book_before=before, book_after=after)
    assert result.filled is True
    assert result.avg_price == 0.50  # maker fills at ITS OWN limit price, not the taker's price
    assert result.filled_size > 0


def test_no_fill_on_mere_touch_buy():
    # Best ask lands EXACTLY at our limit price -- must NOT count as filled.
    before = book(bids=[(0.49, 10)], asks=[(0.55, 20)])
    after = book(bids=[(0.49, 10)], asks=[(0.50, 20)])  # touches 0.50, does not go below
    result = simulate_limit_fill("BUY", limit_price=0.50, remaining_size=10, book_before=before, book_after=after)
    assert result.filled is False
    assert result.filled_size == 0.0


def test_no_fill_when_market_moves_away():
    before = book(bids=[(0.49, 10)], asks=[(0.55, 20)])
    after = book(bids=[(0.49, 10)], asks=[(0.60, 20)])  # moved further away, not through
    result = simulate_limit_fill("BUY", limit_price=0.50, remaining_size=10, book_before=before, book_after=after)
    assert result.filled is False


def test_partial_fill_capped_by_visible_depth():
    # Only 3 units of depth were visible at/through our price in book_before,
    # even though we want to buy 10 -- fill must be capped at 3.
    before = book(bids=[(0.49, 10)], asks=[(0.50, 3)])
    after = book(bids=[(0.47, 10)], asks=[(0.45, 3)])
    result = simulate_limit_fill("BUY", limit_price=0.50, remaining_size=10, book_before=before, book_after=after)
    assert result.filled is True
    assert result.filled_size == 3.0
    assert result.avg_price == 0.50


def test_no_before_snapshot_means_no_fill():
    after = book(bids=[(0.47, 10)], asks=[(0.45, 15)])
    result = simulate_limit_fill("BUY", limit_price=0.50, remaining_size=10, book_before=None, book_after=after)
    assert result.filled is False


def test_sell_side_price_through():
    # Resting SELL limit at 0.60. Best bid must rise STRICTLY above 0.60 to fill.
    before = book(bids=[(0.58, 20)], asks=[(0.61, 5)])
    after = book(bids=[(0.62, 25)], asks=[(0.63, 5)])
    result = simulate_limit_fill("SELL", limit_price=0.60, remaining_size=10, book_before=before, book_after=after)
    assert result.filled is True
    assert result.avg_price == 0.60


def test_sell_side_no_fill_on_touch():
    before = book(bids=[(0.55, 20)], asks=[(0.65, 5)])
    after = book(bids=[(0.60, 20)], asks=[(0.65, 5)])  # exactly touches 0.60
    result = simulate_limit_fill("SELL", limit_price=0.60, remaining_size=10, book_before=before, book_after=after)
    assert result.filled is False


def test_market_order_walks_book_levels():
    b = book(bids=[], asks=[(0.50, 5), (0.55, 5), (0.60, 10)])
    result = simulate_market_fill("BUY", remaining_size=12, book=b)
    assert result.filled is True
    assert result.filled_size == 12.0
    # 5@0.50 + 5@0.55 + 2@0.60 = 2.5+2.75+1.2 = 6.45, avg = 6.45/12
    assert abs(result.avg_price - (2.5 + 2.75 + 1.2) / 12) < 1e-9


def test_market_order_exhausts_book():
    b = book(bids=[], asks=[(0.50, 5)])
    result = simulate_market_fill("BUY", remaining_size=100, book=b)
    assert result.filled is True
    assert result.filled_size == 5.0  # book only had 5 -- can't fill more


def test_market_order_empty_book_no_fill():
    b = book(bids=[], asks=[])
    result = simulate_market_fill("BUY", remaining_size=10, book=b)
    assert result.filled is False

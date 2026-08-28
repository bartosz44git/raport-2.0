from paper.fees import compute_fee_usdc


# Worked examples straight from Polymarket/ctf-exchange docs/Overview.md
# ("Fees" section), baseFeeRate=0.02 -> base_fee_bps=200. Each example's fee
# is expressed there in USDC value ($1.00, $0.20, etc.) regardless of side.
def test_matches_official_doc_example_centered_price():
    # BUY 100 A @ $0.50 -> fee = 2 A tokens ($1.00 value); SELL 100 A' @ $0.50 -> fee = 1.0 C ($1.00).
    assert abs(compute_fee_usdc(price=0.50, size=100, base_fee_bps=200) - 1.00) < 1e-9


def test_matches_official_doc_example_low_price():
    # BUY 100 A @ $0.10 -> fee = 2 A ($0.20 value); SELL 100 A @ $0.90 -> fee = 0.20 C.
    assert abs(compute_fee_usdc(price=0.10, size=100, base_fee_bps=200) - 0.20) < 1e-9
    assert abs(compute_fee_usdc(price=0.90, size=100, base_fee_bps=200) - 0.20) < 1e-9


def test_matches_official_doc_example_high_price():
    # BUY 100 A @ $0.90 -> fee = .222 A ($0.20 value); SELL 100 A @ $0.10 -> fee = 0.20 C.
    assert abs(compute_fee_usdc(price=0.90, size=100, base_fee_bps=200) - 0.20) < 1e-9
    assert abs(compute_fee_usdc(price=0.10, size=100, base_fee_bps=200) - 0.20) < 1e-9


def test_symmetric_around_50_50():
    fee_a = compute_fee_usdc(price=0.30, size=50, base_fee_bps=500)
    fee_b = compute_fee_usdc(price=0.70, size=50, base_fee_bps=500)  # complement price
    assert abs(fee_a - fee_b) < 1e-9


def test_live_base_fee_bps_1000_confirmed_on_target_markets():
    # Confirmed live 2026-08-28 on maker_base_fee/taker_base_fee for our 4
    # target temperature stations via CLOB /markets/{condition_id}.
    fee = compute_fee_usdc(price=0.20, size=25, base_fee_bps=1000)
    assert abs(fee - (0.1 * min(0.20, 0.80) * 25)) < 1e-9


def test_zero_or_one_price_yields_zero_fee():
    assert compute_fee_usdc(price=0.0, size=100, base_fee_bps=200) == 0.0
    assert compute_fee_usdc(price=1.0, size=100, base_fee_bps=200) == 0.0

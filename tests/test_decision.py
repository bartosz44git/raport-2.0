from datetime import datetime, timezone

from risk.risk_manager import RiskManager
from signals.common import Signal
from strategy.decision import decide_order


def make_signal(mechanism, action, p_model, price, locked=False):
    return Signal(
        mechanism=mechanism, market_id="m1", condition_id="c1", question="q", action=action,
        p_model=p_model, price=price, edge_gross=0.1, cost=0.01, edge_net=0.09, confidence=1.0,
        reason="r", generated_at_utc=datetime.now(timezone.utc), extra={"locked": locked},
    )


def now():
    return datetime(2026, 8, 28, 12, tzinfo=timezone.utc)


def test_buy_no_signal_uses_complement_probability_for_sizing():
    """Regression test: a BUY_NO signal's true win probability is 1-p_model,
    not p_model -- pairing p_model directly with the NO price (as an earlier
    bug did) makes Kelly see a near-always-negative edge and zeroes the size
    even when the signal itself reports a large, real edge_net."""
    risk = RiskManager(bankroll_start=100.0)
    # P(YES)=0.0 (very confident YES won't happen), NO priced at 0.90 -> true
    # win probability for BUY_NO is 1-0.0=1.0, a strong genuine edge over 0.90.
    signal = make_signal("S3_TAIL", "BUY_NO", p_model=0.0, price=0.90)
    decision = decide_order(signal, risk, now())
    assert not decision.blocked
    assert decision.size_usdc > 0


def test_buy_yes_signal_uses_p_model_directly():
    risk = RiskManager(bankroll_start=100.0)
    signal = make_signal("S3_TAIL", "BUY_YES", p_model=0.95, price=0.5)
    decision = decide_order(signal, risk, now())
    assert not decision.blocked
    assert decision.size_usdc > 0


def test_s1_locked_uses_market_order_and_flat_cap():
    risk = RiskManager(bankroll_start=100.0)
    signal = make_signal("S1_LOCKIN", "BUY_YES", p_model=1.0, price=0.85, locked=True)
    decision = decide_order(signal, risk, now())
    assert decision.order_type == "MARKET"
    assert abs(decision.size_usdc - 10.0) < 1e-9


def test_s3_uses_limit_order():
    risk = RiskManager(bankroll_start=100.0)
    signal = make_signal("S3_TAIL", "BUY_NO", p_model=0.0, price=0.9)
    decision = decide_order(signal, risk, now())
    assert decision.order_type == "LIMIT"

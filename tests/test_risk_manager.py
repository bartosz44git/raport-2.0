from datetime import datetime, timezone

from risk.risk_manager import RiskManager


def now():
    return datetime(2026, 8, 28, 12, tzinfo=timezone.utc)


def test_kelly_sizing_for_s3_capped_at_max_position_pct():
    rm = RiskManager(bankroll_start=100.0)
    # Large edge: p_model=0.9, price=0.5 -> raw kelly fraction = (0.9-0.5)/(1-0.5)=0.8, *0.25=0.2 -> capped at 5%.
    decision = rm.size_position("S3_TAIL", locked=False, p_model=0.9, price=0.5, as_of_utc=now())
    assert not decision.blocked
    assert abs(decision.size_usdc - 5.0) < 1e-9  # capped at max_position_pct=5% of $100


def test_kelly_sizing_small_edge_below_cap():
    rm = RiskManager(bankroll_start=100.0)
    # p_model=0.55, price=0.50 -> kelly=(0.05)/(0.5)=0.10, *0.25=0.025 -> $2.50, below the 5% cap.
    decision = rm.size_position("S2_MODELRUN", locked=False, p_model=0.55, price=0.50, as_of_utc=now())
    assert abs(decision.size_usdc - 2.5) < 1e-9


def test_no_edge_produces_zero_size():
    rm = RiskManager(bankroll_start=100.0)
    decision = rm.size_position("S3_TAIL", locked=False, p_model=0.4, price=0.5, as_of_utc=now())
    assert decision.blocked is True
    assert decision.size_usdc == 0.0


def test_s1_locked_gets_flat_higher_cap_not_kelly():
    rm = RiskManager(bankroll_start=100.0)
    decision = rm.size_position("S1_LOCKIN", locked=True, p_model=1.0, price=0.85, as_of_utc=now())
    assert not decision.blocked
    assert abs(decision.size_usdc - 10.0) < 1e-9  # 10% of $100, not Kelly-scaled
    assert decision.kelly_fraction is None


def test_s1_not_locked_uses_kelly_like_others():
    rm = RiskManager(bankroll_start=100.0)
    decision = rm.size_position("S1_LOCKIN", locked=False, p_model=0.9, price=0.5, as_of_utc=now())
    assert abs(decision.size_usdc - 5.0) < 1e-9  # same cap as S2/S3, not the LOCKED 10%


def test_max_exposure_blocks_further_sizing():
    rm = RiskManager(bankroll_start=100.0)
    rm.record_fill(30.0)  # already at the 30% exposure cap
    decision = rm.size_position("S3_TAIL", locked=False, p_model=0.9, price=0.5, as_of_utc=now())
    assert decision.blocked is True
    assert "exposure" in decision.reason


def test_exposure_room_partially_available_shrinks_size():
    rm = RiskManager(bankroll_start=100.0)
    rm.record_fill(27.0)  # only $3 of exposure room left out of $30 cap
    decision = rm.size_position("S3_TAIL", locked=False, p_model=0.9, price=0.5, as_of_utc=now())
    assert abs(decision.size_usdc - 3.0) < 1e-9  # shrunk from the $5 cap to remaining room


def test_max_daily_loss_halts_trading():
    rm = RiskManager(bankroll_start=100.0)
    rm.record_settlement(cost_usdc=5.0, pnl_usdc=-11.0, as_of_utc=now())  # -11% of bankroll today
    decision = rm.size_position("S3_TAIL", locked=False, p_model=0.9, price=0.5, as_of_utc=now())
    assert decision.blocked is True
    assert "daily loss" in decision.reason


def test_daily_loss_resets_on_new_day():
    rm = RiskManager(bankroll_start=100.0)
    rm.record_settlement(cost_usdc=5.0, pnl_usdc=-11.0, as_of_utc=now())
    next_day = datetime(2026, 8, 29, 12, tzinfo=timezone.utc)
    decision = rm.size_position("S3_TAIL", locked=False, p_model=0.9, price=0.5, as_of_utc=next_day)
    assert not decision.blocked


def test_kill_switch_triggers_on_drawdown_and_halts_permanently():
    rm = RiskManager(bankroll_start=100.0)
    rm.record_settlement(cost_usdc=5.0, pnl_usdc=-26.0, as_of_utc=now())  # 26% drawdown from $100 peak
    assert rm.kill_switch_triggered is True
    decision = rm.size_position("S3_TAIL", locked=False, p_model=0.9, price=0.5, as_of_utc=now())
    assert decision.blocked is True
    assert "kill-switch" in decision.reason

    # Halts PERMANENTLY -- unlike the daily-loss halt, a new day does not clear it.
    next_day = datetime(2026, 8, 29, 12, tzinfo=timezone.utc)
    decision2 = rm.size_position("S3_TAIL", locked=False, p_model=0.9, price=0.5, as_of_utc=next_day)
    assert decision2.blocked is True


def test_no_martingale_sizing_ignores_prior_loss():
    """Sizing is a pure function of (mechanism, locked, p_model, price) --
    two RiskManagers with different loss histories but the same current
    exposure/daily-loss state must size an identical opportunity identically,
    proving a prior loss never increases the next size."""
    rm_no_loss = RiskManager(bankroll_start=100.0)
    rm_after_loss = RiskManager(bankroll_start=100.0)
    rm_after_loss.record_settlement(cost_usdc=5.0, pnl_usdc=-2.0, as_of_utc=now())  # small loss, well within limits

    d1 = rm_no_loss.size_position("S3_TAIL", locked=False, p_model=0.9, price=0.5, as_of_utc=now())
    d2 = rm_after_loss.size_position("S3_TAIL", locked=False, p_model=0.9, price=0.5, as_of_utc=now())
    assert d1.size_usdc == d2.size_usdc

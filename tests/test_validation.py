from monitoring.validation import MatchedRecord, bootstrap_edge_ci, brier_score, calibration_bins


def rec(p_model, outcome_yes, action="BUY_YES", price=None):
    return MatchedRecord(
        mechanism="S1_LOCKIN", market_id="m", condition_id="c", p_model=p_model, outcome_yes=outcome_yes,
        locked=False, action=action, price=price, edge_net=None, order_id=None,
    )


def test_brier_score_perfect_predictions_is_zero():
    records = [rec(1.0, 1), rec(0.0, 0), rec(1.0, 1)]
    assert brier_score(records) == 0.0


def test_brier_score_worst_predictions_is_one():
    records = [rec(1.0, 0), rec(0.0, 1)]
    assert brier_score(records) == 1.0


def test_brier_score_uninformative_p_half_is_quarter():
    records = [rec(0.5, 1), rec(0.5, 0)]
    assert abs(brier_score(records) - 0.25) < 1e-9


def test_brier_score_empty_is_none():
    assert brier_score([]) is None


def test_calibration_bins_perfect_calibration():
    # 10 records at p=0.9, 9 of which resolve YES -> empirical freq should land in the 0.9 bin near 0.9.
    records = [rec(0.9, 1) for _ in range(9)] + [rec(0.9, 0)]
    bins = calibration_bins(records, n_bins=5)
    top_bin = bins[-1]  # [0.8,1.0) bucket -- 0.9 falls in bin index 4 of 5
    assert top_bin["n"] == 10
    assert abs(top_bin["empirical_freq"] - 0.9) < 1e-9


def test_calibration_bins_empty_bin_has_none_values():
    records = [rec(0.05, 0)]
    bins = calibration_bins(records, n_bins=5)
    assert bins[-1]["n"] == 0
    assert bins[-1]["empirical_freq"] is None


def test_bootstrap_edge_ci_positive_edge_excludes_zero():
    # We paid 0.10 for a bet that always won (payout 1) -- a strong, consistent positive edge.
    records = [rec(0.9, 1, action="BUY_YES", price=0.10) for _ in range(50)]
    ci = bootstrap_edge_ci(records, n_boot=500, seed=1)
    assert ci is not None
    assert ci["mean_realized_edge"] > 0
    assert ci["ci_low"] > 0  # CI excludes 0 -> statistically significant edge


def test_bootstrap_edge_ci_no_edge_includes_zero():
    # Fair coin-flip-like outcomes at a fair price -- edge should hover around 0.
    outcomes = [1, 0] * 25
    records = [rec(0.5, o, action="BUY_YES", price=0.5) for o in outcomes]
    ci = bootstrap_edge_ci(records, n_boot=500, seed=1)
    assert ci is not None
    assert ci["ci_low"] <= 0 <= ci["ci_high"]


def test_bootstrap_edge_ci_no_priced_signals_returns_none():
    records = [rec(0.9, 1, action=None, price=None)]
    assert bootstrap_edge_ci(records) is None


def test_bootstrap_edge_ci_buy_no_side_computed_correctly():
    # BUY_NO at price 0.10 when outcome_yes=0 (i.e. NO won) -> realized edge = (1-0) - 0.10 = 0.90.
    records = [rec(0.1, 0, action="BUY_NO", price=0.10) for _ in range(30)]
    ci = bootstrap_edge_ci(records, n_boot=300, seed=2)
    assert abs(ci["mean_realized_edge"] - 0.90) < 1e-9

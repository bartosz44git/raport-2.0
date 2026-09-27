from datetime import datetime, timezone

from model.bucket_probability import estimate_bucket_probability
from helpers import make_ensemble_fetch, make_rules, make_running_extreme


def test_locked_yes_threshold_above_high():
    # "high >= 90F", running max already 91F (32.8C) -> locked YES, no ensemble needed.
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=32.8, metric="high")  # ~91.0F
    est = estimate_bucket_probability(rules, running, ensemble_fetch=None, as_of_utc=datetime.now(timezone.utc))
    assert est.locked is True
    assert est.locked_direction == "yes"
    assert est.p_model == 1.0


def test_locked_no_threshold_below_high():
    # "high <= 79F", running max already 82F (27.8C) -> locked NO forever.
    rules = make_rules(metric="high", bucket_kind="threshold_below", lower=None, upper=79.0)
    running = make_running_extreme(value_c=27.8, metric="high")  # ~82.0F
    est = estimate_bucket_probability(rules, running, ensemble_fetch=None, as_of_utc=datetime.now(timezone.utc))
    assert est.locked is True
    assert est.locked_direction == "no"
    assert est.p_model == 0.0


def test_range_bucket_currently_contained_is_not_locked():
    # "between 84-85F", running max currently 84.3F -> contained NOW, but NOT
    # locked (could still rise past 85F later), so it must fall through to
    # the ensemble blend rather than returning LOCKED.
    rules = make_rules(metric="high", bucket_kind="range", lower=84.0, upper=85.0)
    running_c = (84.3 - 32) * 5 / 9
    running = make_running_extreme(value_c=running_c, metric="high")
    fetch = make_ensemble_fetch(
        "KLGA",
        {"ecmwf": {"01": [30.0]}},  # ~86F remaining -> combined = max(84.3F obs, 86F) = 86F -> outside range
        hours_utc=[20],
    )
    est = estimate_bucket_probability(rules, running, fetch, as_of_utc=datetime(2026, 8, 28, 16, tzinfo=timezone.utc))
    assert est.locked is False
    assert est.p_model == 0.0  # the one member pushes the combined value out of the range


def test_not_locked_blends_ensemble_members():
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=25.0, metric="high")  # 77F, well below threshold
    # 2 models, 2 members each; remaining-day forecasts in C: 90F=32.2C, 88F=31.1C
    fetch = make_ensemble_fetch(
        "KLGA",
        {
            "ecmwf": {"01": [32.2], "02": [31.1]},  # one hits 90F+, one doesn't
            "gfs": {"01": [32.2], "02": [32.2]},  # both hit
        },
        hours_utc=[20],
    )
    est = estimate_bucket_probability(rules, running, fetch, as_of_utc=datetime(2026, 8, 28, 16, tzinfo=timezone.utc))
    assert est.locked is False
    assert est.n_models_used == 2
    assert abs(est.per_model_p["ecmwf"] - 0.5) < 1e-9
    assert abs(est.per_model_p["gfs"] - 1.0) < 1e-9
    assert abs(est.p_model - 0.75) < 1e-9  # equal-weight average of 0.5 and 1.0


def test_no_ensemble_and_no_lock_returns_uninformative():
    rules = make_rules(metric="high", bucket_kind="threshold_above", lower=90.0)
    running = make_running_extreme(value_c=25.0, metric="high")
    est = estimate_bucket_probability(rules, running, ensemble_fetch=None, as_of_utc=datetime.now(timezone.utc))
    assert est.locked is False
    assert est.p_model == 0.5
    assert est.n_models_used == 0

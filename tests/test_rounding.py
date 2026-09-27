from market.rounding import apply_rounding, c_to_f, c_to_unit, round_half_up


def test_c_to_f_known_values():
    assert c_to_f(0) == 32
    assert c_to_f(100) == 212
    assert abs(c_to_f(22.2) - 71.96) < 1e-9


def test_round_half_up_matches_meteorological_convention():
    assert round_half_up(71.5) == 72
    assert round_half_up(71.4) == 71
    assert round_half_up(-0.5) == -1  # away from zero, not banker's rounding


def test_apply_rounding_as_reported_is_noop():
    assert apply_rounding(71.96, "as_reported") == 71.96


def test_apply_rounding_nearest_integer():
    assert apply_rounding(71.96, "nearest_integer") == 72


def test_c_to_unit_celsius_passthrough():
    assert c_to_unit(21.3, "C") == 21.3

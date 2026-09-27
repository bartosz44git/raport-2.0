from datetime import datetime, timezone, date

from weather.ensemble import EnsembleFetch, EnsembleMember
from weather.ensemble_extreme import compute_member_daily_extremes, quantiles_c


def _member(model, member, hour_utc, temp_c):
    return EnsembleMember(
        model=model,
        member=member,
        valid_time_utc=datetime(2026, 8, 28, hour_utc, 0, tzinfo=timezone.utc),
        temperature_c=temp_c,
    )


def test_per_member_daily_high_picks_max_within_local_day():
    # America/New_York EDT = UTC-4, so local Aug 28 covers UTC 04:00 Aug28..03:59 Aug29.
    fetch = EnsembleFetch(
        station="KLGA",
        fetched_at_utc=datetime.now(timezone.utc),
        members=[
            _member("ecmwf", "01", 12, 20.0),  # 08:00 local
            _member("ecmwf", "01", 20, 28.0),  # 16:00 local — daily max
            _member("ecmwf", "02", 16, 25.0),  # different member
        ],
    )
    extremes = compute_member_daily_extremes(fetch, "high", "America/New_York", date(2026, 8, 28))
    by_member = {e.member: e.value_c for e in extremes}
    assert by_member["01"] == 28.0
    assert by_member["02"] == 25.0


def test_per_member_daily_low_picks_min():
    fetch = EnsembleFetch(
        station="KLGA",
        fetched_at_utc=datetime.now(timezone.utc),
        members=[
            _member("ecmwf", "01", 9, 12.0),  # 05:00 local — coldest
            _member("ecmwf", "01", 20, 28.0),
        ],
    )
    extremes = compute_member_daily_extremes(fetch, "low", "America/New_York", date(2026, 8, 28))
    assert extremes[0].value_c == 12.0


def test_hours_outside_local_day_excluded():
    fetch = EnsembleFetch(
        station="KLGA",
        fetched_at_utc=datetime.now(timezone.utc),
        members=[
            _member("ecmwf", "01", 12, 20.0),  # in-window
        ],
    )
    # far outside Aug 28 local day entirely (different date object)
    extremes = compute_member_daily_extremes(fetch, "high", "America/New_York", date(2026, 9, 1))
    assert extremes == []


def test_quantiles_c_known_values():
    vals = [10.0, 20.0, 30.0, 40.0, 50.0]
    q = quantiles_c(vals, quantiles=(0.0, 0.5, 1.0))
    assert q["p0"] == 10.0
    assert q["p50"] == 30.0
    assert q["p100"] == 50.0

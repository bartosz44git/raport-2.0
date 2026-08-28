from datetime import date, datetime, timezone

from weather.current_extreme import compute_running_extreme


class Obs:
    def __init__(self, ts: datetime, temp_c: float | None):
        self.obs_timestamp_utc = ts
        self.temperature_c = temp_c


def test_running_high_picks_max_in_window():
    tz = "America/New_York"
    d = date(2026, 8, 28)
    obs = [
        Obs(datetime(2026, 8, 28, 12, 0, tzinfo=timezone.utc), 20.0),  # 08:00 local
        Obs(datetime(2026, 8, 28, 16, 0, tzinfo=timezone.utc), 28.0),  # 12:00 local — peak
        Obs(datetime(2026, 8, 28, 20, 0, tzinfo=timezone.utc), 25.0),  # 16:00 local
    ]
    result = compute_running_extreme("KLGA", obs, "high", tz, d)
    assert result is not None
    assert result.value_c == 28.0
    assert result.n_observations == 3


def test_running_low_picks_min_in_window():
    tz = "America/New_York"
    d = date(2026, 8, 28)
    obs = [
        Obs(datetime(2026, 8, 28, 12, 0, tzinfo=timezone.utc), 20.0),
        Obs(datetime(2026, 8, 28, 16, 0, tzinfo=timezone.utc), 28.0),
        Obs(datetime(2026, 8, 28, 9, 0, tzinfo=timezone.utc), 15.0),  # 05:00 local — coldest
    ]
    result = compute_running_extreme("KLGA", obs, "low", tz, d)
    assert result is not None
    assert result.value_c == 15.0


def test_excludes_observations_outside_local_calendar_day():
    # America/New_York is EDT (UTC-4) in August.
    tz = "America/New_York"
    d = date(2026, 8, 28)
    obs = [
        Obs(datetime(2026, 8, 27, 23, 0, tzinfo=timezone.utc), 99.0),  # 19:00 local Aug 27 — previous day
        Obs(datetime(2026, 8, 29, 5, 0, tzinfo=timezone.utc), 99.0),  # 01:00 local Aug 29 — next day
        Obs(datetime(2026, 8, 28, 16, 0, tzinfo=timezone.utc), 22.0),  # 12:00 local Aug 28 — in window
    ]
    result = compute_running_extreme("KLGA", obs, "high", tz, d)
    assert result is not None
    assert result.value_c == 22.0
    assert result.n_observations == 1


def test_as_of_utc_excludes_future_observations():
    tz = "America/New_York"
    d = date(2026, 8, 28)
    obs = [
        Obs(datetime(2026, 8, 28, 12, 0, tzinfo=timezone.utc), 20.0),
        Obs(datetime(2026, 8, 28, 20, 0, tzinfo=timezone.utc), 30.0),  # would be max, but after as_of
    ]
    as_of = datetime(2026, 8, 28, 14, 0, tzinfo=timezone.utc)
    result = compute_running_extreme("KLGA", obs, "high", tz, d, as_of_utc=as_of)
    assert result is not None
    assert result.value_c == 20.0
    assert result.n_observations == 1


def test_no_observations_in_window_returns_none():
    tz = "America/New_York"
    d = date(2026, 8, 28)
    obs = [Obs(datetime(2026, 8, 27, 12, 0, tzinfo=timezone.utc), 20.0)]
    result = compute_running_extreme("KLGA", obs, "high", tz, d)
    assert result is None


def test_null_temperature_observations_ignored():
    tz = "America/New_York"
    d = date(2026, 8, 28)
    obs = [
        Obs(datetime(2026, 8, 28, 12, 0, tzinfo=timezone.utc), None),
        Obs(datetime(2026, 8, 28, 16, 0, tzinfo=timezone.utc), 22.0),
    ]
    result = compute_running_extreme("KLGA", obs, "high", tz, d)
    assert result is not None
    assert result.n_observations == 1

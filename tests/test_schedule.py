from datetime import datetime, timezone

from monitoring.schedule import (
    OBS_INTERVAL_ACTIVE_S,
    OBS_INTERVAL_INACTIVE_S,
    DueTracker,
    is_station_active_hours,
    observation_interval_s,
)


def test_active_hours_true_during_window():
    # 15:00 UTC = 11:00 EDT (America/New_York, UTC-4 in August) -- within 10-20.
    now = datetime(2026, 8, 28, 15, 0, tzinfo=timezone.utc)
    assert is_station_active_hours("America/New_York", now) is True


def test_active_hours_false_outside_window():
    # 09:00 UTC = 05:00 EDT -- before 10:00 local.
    now = datetime(2026, 8, 28, 9, 0, tzinfo=timezone.utc)
    assert is_station_active_hours("America/New_York", now) is False


def test_observation_interval_switches_with_active_hours():
    active = datetime(2026, 8, 28, 15, 0, tzinfo=timezone.utc)
    inactive = datetime(2026, 8, 28, 9, 0, tzinfo=timezone.utc)
    assert observation_interval_s("America/New_York", active) == OBS_INTERVAL_ACTIVE_S
    assert observation_interval_s("America/New_York", inactive) == OBS_INTERVAL_INACTIVE_S


def test_due_tracker_first_call_always_due():
    d = DueTracker()
    now = datetime(2026, 8, 28, 12, 0, tzinfo=timezone.utc)
    assert d.is_due("key", 60, now) is True


def test_due_tracker_not_due_until_interval_elapsed():
    d = DueTracker()
    t0 = datetime(2026, 8, 28, 12, 0, 0, tzinfo=timezone.utc)
    d.mark_ran("key", t0)
    t1 = t0.replace(second=30)
    assert d.is_due("key", 60, t1) is False
    t2 = t0.replace(second=59, microsecond=999999)
    assert d.is_due("key", 60, t2) is False


def test_due_tracker_due_after_interval_elapsed():
    d = DueTracker()
    t0 = datetime(2026, 8, 28, 12, 0, 0, tzinfo=timezone.utc)
    d.mark_ran("key", t0)
    t1 = datetime(2026, 8, 28, 12, 1, 0, tzinfo=timezone.utc)  # exactly 60s later
    assert d.is_due("key", 60, t1) is True

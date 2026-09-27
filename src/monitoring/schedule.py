"""Per-subsystem polling cadence for the event-driven loop (monitoring/loop.py).

Not a fixed interval: observations poll faster while a station's intraday
window is active, model-run checks are frequent enough to guarantee the
brief's ≤2 minute end-to-end reaction budget, and order books refresh both
on-demand (before any decision) and periodically for open positions.
"""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

OBS_INTERVAL_ACTIVE_S = 60
OBS_INTERVAL_INACTIVE_S = 600
MODEL_RUN_CHECK_INTERVAL_S = 60
OPEN_POSITION_BOOK_REFRESH_S = 300
ACTIVE_LOCAL_HOUR_START = 10
ACTIVE_LOCAL_HOUR_END = 20


def is_station_active_hours(tz_name: str, now_utc: datetime) -> bool:
    local = now_utc.astimezone(ZoneInfo(tz_name))
    return ACTIVE_LOCAL_HOUR_START <= local.hour < ACTIVE_LOCAL_HOUR_END


def observation_interval_s(tz_name: str, now_utc: datetime) -> int:
    return OBS_INTERVAL_ACTIVE_S if is_station_active_hours(tz_name, now_utc) else OBS_INTERVAL_INACTIVE_S


class DueTracker:
    """Tracks last-run time per key and tells the loop when a subsystem is due again."""

    def __init__(self) -> None:
        self._last_run: dict[str, datetime] = {}

    def is_due(self, key: str, interval_s: int, now_utc: datetime) -> bool:
        last = self._last_run.get(key)
        if last is None:
            return True
        return (now_utc - last).total_seconds() >= interval_s

    def mark_ran(self, key: str, now_utc: datetime) -> None:
        self._last_run[key] = now_utc

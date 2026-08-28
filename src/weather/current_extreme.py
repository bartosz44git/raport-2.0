"""Running max/min temperature for a station's local calendar day, computed
from a set of immutable observations — the live-observable quantity behind
the S1 LOCK-IN signal.

Temperatures are handled in °C with full precision throughout; conversion to
the market's unit and rounding rule happens only at signal/resolution time
(src/market/rules.py), never here.
"""
from __future__ import annotations

from datetime import date, datetime, time
from typing import Literal, Optional, Protocol, Sequence
from zoneinfo import ZoneInfo

from pydantic import BaseModel


class HasTempObservation(Protocol):
    obs_timestamp_utc: datetime
    temperature_c: Optional[float]


class RunningExtreme(BaseModel):
    station: str
    metric: Literal["high", "low"]
    local_date: date
    value_c: float
    at_utc: datetime
    n_observations: int
    as_of_utc: datetime


def compute_running_extreme(
    station: str,
    observations: Sequence[HasTempObservation],
    metric: Literal["high", "low"],
    tz_name: str,
    local_date: date,
    window_local_start: str = "00:00:00",
    window_local_end: str = "23:59:59",
    as_of_utc: Optional[datetime] = None,
) -> Optional[RunningExtreme]:
    tz = ZoneInfo(tz_name)
    sh, sm, ss = (int(x) for x in window_local_start.split(":"))
    eh, em, es = (int(x) for x in window_local_end.split(":"))
    window_start_local = datetime.combine(local_date, time(sh, sm, ss), tzinfo=tz)
    window_end_local = datetime.combine(local_date, time(eh, em, es), tzinfo=tz)

    in_window = [
        o
        for o in observations
        if o.temperature_c is not None
        and window_start_local <= o.obs_timestamp_utc.astimezone(tz) <= window_end_local
        and (as_of_utc is None or o.obs_timestamp_utc <= as_of_utc)
    ]
    if not in_window:
        return None
    pick = (
        max(in_window, key=lambda o: o.temperature_c)
        if metric == "high"
        else min(in_window, key=lambda o: o.temperature_c)
    )
    return RunningExtreme(
        station=station,
        metric=metric,
        local_date=local_date,
        value_c=pick.temperature_c,
        at_utc=pick.obs_timestamp_utc,
        n_observations=len(in_window),
        as_of_utc=as_of_utc or max(o.obs_timestamp_utc for o in in_window),
    )

"""Per-member daily extreme (max/min) derived from ensemble hourly forecasts,
in the station's local calendar day — the building block for the S1/S3
signal models (Phase 3)."""
from __future__ import annotations

from datetime import date
from typing import Literal
from zoneinfo import ZoneInfo

import numpy as np
from pydantic import BaseModel

from weather.ensemble import EnsembleFetch

_DEFAULT_QUANTILES = (0.1, 0.25, 0.5, 0.75, 0.9)


class MemberDailyExtreme(BaseModel):
    model: str
    member: str
    value_c: float


def compute_member_daily_extremes(
    fetch: EnsembleFetch,
    metric: Literal["high", "low"],
    tz_name: str,
    local_date: date,
) -> list[MemberDailyExtreme]:
    tz = ZoneInfo(tz_name)
    by_key: dict[tuple[str, str], list[float]] = {}
    for m in fetch.members:
        if m.valid_time_utc.astimezone(tz).date() != local_date:
            continue
        by_key.setdefault((m.model, m.member), []).append(m.temperature_c)
    out: list[MemberDailyExtreme] = []
    for (model, member), vals in by_key.items():
        v = max(vals) if metric == "high" else min(vals)
        out.append(MemberDailyExtreme(model=model, member=member, value_c=v))
    return out


def quantiles_c(values: list[float], quantiles: tuple[float, ...] = _DEFAULT_QUANTILES) -> dict[str, float]:
    arr = np.asarray(values, dtype=float)
    return {f"p{int(round(q * 100))}": float(np.quantile(arr, q)) for q in quantiles}

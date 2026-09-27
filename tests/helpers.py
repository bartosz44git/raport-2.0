"""Shared synthetic test fixtures for Phase 3 signal tests."""
from __future__ import annotations

from datetime import date, datetime, timezone

from market.rules import Bucket, MarketRules
from weather.current_extreme import RunningExtreme
from weather.ensemble import EnsembleFetch, EnsembleMember


def make_rules(
    metric="high",
    bucket_kind="threshold_above",
    lower=90.0,
    upper=None,
    unit="F",
    rounding="nearest_integer",
    station="KLGA",
    tz="America/New_York",
    measurement_date=date(2026, 8, 28),
) -> MarketRules:
    return MarketRules(
        station=station,
        timezone=tz,
        metric=metric,
        unit=unit,
        bucket=Bucket(kind=bucket_kind, lower=lower, upper=upper),
        rounding=rounding,
        resolution_source="NWS_TIMESERIES",
        measurement_date=measurement_date,
    )


def make_running_extreme(value_c: float, metric="high", station="KLGA", as_of=None) -> RunningExtreme:
    as_of = as_of or datetime(2026, 8, 28, 16, 0, tzinfo=timezone.utc)
    return RunningExtreme(
        station=station,
        metric=metric,
        local_date=date(2026, 8, 28),
        value_c=value_c,
        at_utc=as_of,
        n_observations=10,
        as_of_utc=as_of,
    )


def make_ensemble_fetch(station: str, model_member_temps_c: dict[str, dict[str, list[float]]], hours_utc: list[int]) -> EnsembleFetch:
    """model_member_temps_c: {model: {member: [temp_c per hour, same length as hours_utc]}}"""
    members = []
    for model, member_map in model_member_temps_c.items():
        for member, temps in member_map.items():
            for hour, temp in zip(hours_utc, temps):
                members.append(
                    EnsembleMember(
                        model=model,
                        member=member,
                        valid_time_utc=datetime(2026, 8, 28, hour, 0, tzinfo=timezone.utc),
                        temperature_c=temp,
                    )
                )
    return EnsembleFetch(station=station, fetched_at_utc=datetime.now(timezone.utc), members=members)

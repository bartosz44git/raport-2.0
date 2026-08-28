"""Read-only client for the Open-Meteo ensemble forecast API.

Model codes and live-verified response shape (2026-08-28, KLGA coordinates):
    ecmwf_ifs025  -> columns temperature_2m[_member{NN}]_ecmwf_ifs025_ensemble (50 members + control)
    gfs025        -> columns temperature_2m[_member{NN}]_ncep_gefs025          (30 members + control)
    icon_seamless -> columns temperature_2m[_member{NN}]_icon_seamless_eps     (40 members + control)
    gem_global    -> columns temperature_2m[_member{NN}]_gem_global_ensemble   (20 members + control)
The requested model code and the returned column suffix differ (e.g.
requesting "gfs025" returns columns suffixed "_ncep_gefs025") — this is
Open-Meteo's real naming, not a bug; we store the column suffix verbatim as
`model` so provenance stays traceable to the actual API response.

The response contains no model-run/initialization timestamp anywhere (also
checked api.open-meteo.com/v1/forecast and the raw HTTP headers) — see
weather/model_runs.py for how run changes are detected without it.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Optional

import httpx
from pydantic import BaseModel

from utils.config import settings

MODEL_CODES = ["ecmwf_ifs025", "gfs025", "icon_seamless", "gem_global"]

_COLUMN_RE = re.compile(r"^temperature_2m(?:_member(\d+))?_(.+)$")


class EnsembleMember(BaseModel):
    model: str
    member: str  # "control" or zero-padded member number, e.g. "01"
    valid_time_utc: datetime
    temperature_c: float


class EnsembleFetch(BaseModel):
    station: str
    fetched_at_utc: datetime
    members: list[EnsembleMember]


class EnsembleClient:
    def __init__(self, base_url: Optional[str] = None, timeout: Optional[float] = None):
        self._client = httpx.AsyncClient(
            base_url=base_url or "https://ensemble-api.open-meteo.com",
            timeout=timeout or settings.http_timeout_s,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch(self, station: str, lat: float, lon: float, forecast_days: int = 3) -> EnsembleFetch:
        r = await self._client.get(
            "/v1/ensemble",
            params={
                "latitude": lat,
                "longitude": lon,
                "hourly": "temperature_2m",
                "models": ",".join(MODEL_CODES),
                "forecast_days": forecast_days,
                "timezone": "UTC",
            },
        )
        r.raise_for_status()
        data = r.json()
        fetched = datetime.now(timezone.utc)
        times = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in data["hourly"]["time"]]

        members: list[EnsembleMember] = []
        for col, series in data["hourly"].items():
            if col == "time":
                continue
            m = _COLUMN_RE.match(col)
            if not m:
                continue
            member_no, model_suffix = m.group(1), m.group(2)
            member_label = member_no if member_no else "control"
            for t, v in zip(times, series):
                if v is None:
                    continue
                members.append(
                    EnsembleMember(model=model_suffix, member=member_label, valid_time_utc=t, temperature_c=float(v))
                )
        return EnsembleFetch(station=station, fetched_at_utc=fetched, members=members)

"""Read-only client for aviationweather.gov METAR data.

aviationweather.gov's JSON API already decodes the METAR temperature group —
including the high-precision `T`-group remark (e.g. `T02220206` -> 22.2°C) —
into the `temp` field (confirmed live 2026-08-28: KLGA METAR `22/21` with
remark `T02220206` returns `temp: 22.2`). We use that decoded field directly
rather than re-parsing `rawOb` ourselves, which would just reimplement
decoding the API already performs. `rawOb` is still stored for provenance.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import httpx
from pydantic import BaseModel

from utils.config import settings


class MetarObservation(BaseModel):
    station: str
    obs_timestamp_utc: datetime
    temperature_c: Optional[float]
    raw_metar: str
    fetched_at_utc: datetime


class MetarClient:
    def __init__(self, base_url: str = "https://aviationweather.gov", timeout: Optional[float] = None):
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout or settings.http_timeout_s)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_recent(self, station_icao: str, hours: int = 6) -> list[MetarObservation]:
        r = await self._client.get(
            "/api/data/metar", params={"ids": station_icao, "format": "json", "hours": hours}
        )
        r.raise_for_status()
        data = r.json()
        fetched = datetime.now(timezone.utc)
        out: list[MetarObservation] = []
        for item in data:
            report_time = item.get("reportTime")
            if not report_time:
                continue
            out.append(
                MetarObservation(
                    station=station_icao,
                    obs_timestamp_utc=datetime.fromisoformat(report_time.replace("Z", "+00:00")),
                    temperature_c=item.get("temp"),
                    raw_metar=item.get("rawOb", ""),
                    fetched_at_utc=fetched,
                )
            )
        return out

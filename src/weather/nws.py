"""Read-only client for NWS (api.weather.gov) station observations.

Station ids are the same ICAO codes api.weather.gov uses for `/stations/{id}`
(KLGA, KMDW, KORD, KLAX, KMIA) — confirmed live 2026-08-28, e.g. KLGA ->
"New York, La Guardia Airport". NWS requests a descriptive User-Agent per
their API usage policy.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import httpx
from pydantic import BaseModel

from utils.config import settings

_USER_AGENT = "polymarket-temp-paper-trading-research (contact: none, non-commercial research)"


class NWSObservation(BaseModel):
    station: str
    obs_timestamp_utc: datetime
    temperature_c: Optional[float]
    raw_message: str
    fetched_at_utc: datetime


class NWSClient:
    def __init__(self, base_url: str = "https://api.weather.gov", timeout: Optional[float] = None):
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout or settings.http_timeout_s,
            headers={"Accept": "application/geo+json", "User-Agent": _USER_AGENT},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_observations(self, station_icao: str, limit: int = 100) -> list[NWSObservation]:
        r = await self._client.get(f"/stations/{station_icao}/observations", params={"limit": limit})
        r.raise_for_status()
        data = r.json()
        fetched = datetime.now(timezone.utc)
        out: list[NWSObservation] = []
        for feature in data.get("features", []):
            p = feature["properties"]
            temp = (p.get("temperature") or {}).get("value")
            out.append(
                NWSObservation(
                    station=station_icao,
                    obs_timestamp_utc=datetime.fromisoformat(p["timestamp"]),
                    temperature_c=float(temp) if temp is not None else None,
                    raw_message=p.get("rawMessage") or "",
                    fetched_at_utc=fetched,
                )
            )
        return out

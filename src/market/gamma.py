"""Read-only client for the public Polymarket Gamma API.

PAPER ONLY: this module (and this codebase) performs GET requests exclusively.
"""
from __future__ import annotations

import re
from typing import Any

import httpx

from utils.config import settings

# A market/event is a temperature market for our universe iff its title
# matches this pattern. Filtering is by text because Gamma tags are not
# guaranteed stable; the rules parser then enforces station-level precision.
TEMP_TITLE_RE = re.compile(
    r"(highest|lowest)\s+temperature\s+in\s+(nyc|new\s+york|chicago|los\s+angeles|la|miami)\b",
    re.IGNORECASE,
)

_TAG_SLUGS = ("weather", "temperature", "climate")
_MAX_PAGES_FALLBACK = 30
_PAGE_SIZE = 100


class GammaClient:
    def __init__(self, base_url: str | None = None, timeout: float | None = None):
        self._client = httpx.AsyncClient(
            base_url=base_url or settings.gamma_base_url,
            timeout=timeout or settings.http_timeout_s,
            headers={"Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get_events_page(
        self, offset: int, tag_slug: str | None, active: bool, closed: bool
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "active": "true" if active else "false",
            "closed": "true" if closed else "false",
            "limit": _PAGE_SIZE,
            "offset": offset,
            "order": "endDate",
            "ascending": "false",
        }
        if tag_slug:
            params["tag_slug"] = tag_slug
        r = await self._client.get("/events", params=params)
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, list):
            raise ValueError(f"Gamma /events returned non-list payload: {type(data)}")
        return data

    async def discover_temperature_events(self) -> list[dict[str, Any]]:
        """Return raw Gamma event dicts (with embedded markets) whose title is a
        daily temperature market for one of our four cities.

        Strategy: try tag-filtered listing first (cheap); if no temperature
        events show up under any known tag, fall back to paging the full
        active-event listing and filtering by title.
        """
        for tag in _TAG_SLUGS:
            events = await self._collect(tag, active=True, closed=False, max_pages=_MAX_PAGES_FALLBACK)
            if events:
                return events
        return await self._collect(None, active=True, closed=False, max_pages=_MAX_PAGES_FALLBACK)

    async def discover_resolved_temperature_events(self, max_pages: int = 20) -> list[dict[str, Any]]:
        """Return raw Gamma event dicts for RESOLVED (closed) temperature
        markets — used by forward validation to fetch real outcomes.
        Newest-resolved first (order=endDate, descending)."""
        for tag in _TAG_SLUGS:
            events = await self._collect(tag, active=False, closed=True, max_pages=max_pages)
            if events:
                return events
        return await self._collect(None, active=False, closed=True, max_pages=max_pages)

    async def _collect(self, tag_slug: str | None, active: bool, closed: bool, max_pages: int) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        offset = 0
        for _ in range(max_pages):
            page = await self._get_events_page(offset, tag_slug, active, closed)
            if not page:
                break
            for ev in page:
                title = ev.get("title") or ev.get("question") or ""
                if TEMP_TITLE_RE.search(title):
                    found.append(ev)
            if len(page) < _PAGE_SIZE:
                break
            offset += _PAGE_SIZE
        return found

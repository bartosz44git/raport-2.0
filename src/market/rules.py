"""Parser of Polymarket temperature-market rules.

Input: raw `question` + `description` text of a market (plus an optional
end-date hint used only to infer a missing year). Output: a fully explicit
`MarketRules`, or an UNPARSEABLE verdict with human-readable reasons.

Hard rule: anything ambiguous (bare city without a station, missing unit,
unknown resolution source, missing date) → UNPARSEABLE and the market is
excluded from trading. We never guess.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel

from utils.stations import STATION_PHRASES, STATIONS

MONTHS = {
    m: i + 1
    for i, m in enumerate(
        ["january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"]
    )
}


class Bucket(BaseModel):
    """Inclusive/exclusive bounds in the market's own unit (after rounding rule)."""
    kind: Literal["exact", "range", "threshold_above", "threshold_below"]
    lower: Optional[float] = None
    upper: Optional[float] = None
    lower_inclusive: bool = True
    upper_inclusive: bool = True

    def contains(self, value: float) -> bool:
        """Whether `value` (already converted to the market's unit and
        rounded per the market's rounding rule) satisfies this bucket."""
        if self.kind == "exact":
            return value == self.lower
        if self.kind == "range":
            lo_ok = value >= self.lower if self.lower_inclusive else value > self.lower
            hi_ok = value <= self.upper if self.upper_inclusive else value < self.upper
            return lo_ok and hi_ok
        if self.kind == "threshold_above":
            return value >= self.lower if self.lower_inclusive else value > self.lower
        if self.kind == "threshold_below":
            return value <= self.upper if self.upper_inclusive else value < self.upper
        raise ValueError(f"unknown bucket kind {self.kind!r}")


class MarketRules(BaseModel):
    station: str                     # ICAO, one of STATIONS
    timezone: str                    # IANA tz of the station
    metric: Literal["high", "low"]
    unit: Literal["F", "C"]
    bucket: Bucket
    rounding: Literal["as_reported", "nearest_integer"]
    # NWS_TIMESERIES: NOAA/NWS regional hourly-observations table
    # (weather.gov/wrh/timeseries) — the source actually used by every live
    # Polymarket temperature market observed on 2026-08-28, with Weather
    # Underground as an undocumented-API secondary fallback we cannot query.
    resolution_source: Literal["NWS_CLI", "METAR", "NWS_TIMESERIES"]
    measurement_date: date
    # Measurement window in station-LOCAL time. NWS CLI daily reports cover the
    # local calendar day; refined per-source handling lives in the weather layer.
    window_local_start: str = "00:00:00"
    window_local_end: str = "23:59:59"


class ParseResult(BaseModel):
    ok: bool
    rules: Optional[MarketRules] = None
    unparseable_reasons: list[str] = []


def _find_station(text: str) -> tuple[Optional[str], Optional[str]]:
    """Return (icao, reason). Reason set only on failure."""
    up = text.upper()
    hits = {
        icao
        for phrase, icao in STATION_PHRASES.items()
        if re.search(r"(?<![A-Z0-9])" + re.escape(phrase) + r"(?![A-Z0-9])", up)
    }
    if len(hits) == 1:
        return hits.pop(), None
    if len(hits) > 1:
        return None, f"multiple station identifiers found: {sorted(hits)}"
    return None, "no unambiguous station identifier (bare city name is not enough)"


def _find_metric(text: str) -> Optional[Literal["high", "low"]]:
    low = text.lower()
    has_high = re.search(r"\b(highest|maximum|max)\s+temperature\b", low) is not None
    has_low = re.search(r"\b(lowest|minimum|min)\s+temperature\b", low) is not None
    if has_high and not has_low:
        return "high"
    if has_low and not has_high:
        return "low"
    return None


def _find_unit(text: str) -> Optional[Literal["F", "C"]]:
    # Decisive phrasing first: real Polymarket descriptions state the actual
    # resolution unit explicitly (e.g. "recorded ... in degrees Fahrenheit",
    # "measures temperatures to whole degrees Fahrenheit") even while a
    # separate, unrelated sentence explains how to toggle a UI between °F/°C
    # display — that toggle mention must not create a false "ambiguous" unit.
    decisive = re.findall(
        r"(?:measures temperatures to[\w\s]*degrees|(?:recorded|reported)?\s*in degrees)\s+(fahrenheit|celsius)",
        text,
        re.IGNORECASE,
    )
    decisive_units = {u.lower() for u in decisive}
    if len(decisive_units) == 1:
        return "F" if "fahrenheit" in decisive_units else "C"

    has_f = re.search(r"°\s*F|\bfahrenheit\b", text, re.IGNORECASE) is not None
    has_c = re.search(r"°\s*C|\bcelsius\b", text, re.IGNORECASE) is not None
    if has_f and not has_c:
        return "F"
    if has_c and not has_f:
        return "C"
    return None


_NUM = r"(-?\d+(?:\.\d+)?)"


def _find_bucket(*texts: str) -> Optional[Bucket]:
    """Try each text (question first, then outcome, then description) and
    return the first bucket pattern that matches."""
    for text in texts:
        if not text:
            continue
        t = text.lower()

        m = re.search(_NUM + r"\s*°?\s*[fc]?\s*(?:or|and)\s+(?:above|higher|more|greater)", t)
        if m:
            return Bucket(kind="threshold_above", lower=float(m.group(1)))

        m = re.search(_NUM + r"\s*°?\s*[fc]?\s*(?:or|and)\s+(?:below|lower|less)", t)
        if m:
            return Bucket(kind="threshold_below", upper=float(m.group(1)))

        m = re.search(r"(?:higher|greater|more)\s+than\s+" + _NUM, t)
        if m:
            return Bucket(kind="threshold_above", lower=float(m.group(1)), lower_inclusive=False)

        m = re.search(r"(?:less|lower)\s+than\s+" + _NUM, t)
        if m:
            return Bucket(kind="threshold_below", upper=float(m.group(1)), upper_inclusive=False)

        m = re.search(r"(?:at\s+least\s+)" + _NUM, t)
        if m:
            return Bucket(kind="threshold_above", lower=float(m.group(1)))

        m = re.search(_NUM + r"\s*[-–—]\s*" + _NUM + r"\s*°", t)
        if m:
            lo, hi = float(m.group(1)), float(m.group(2))
            if lo > hi:
                return None
            return Bucket(kind="range", lower=lo, upper=hi)

        m = re.search(r"between\s+" + _NUM + r"\s*(?:and|[-–])\s*" + _NUM, t)
        if m:
            lo, hi = float(m.group(1)), float(m.group(2))
            if lo > hi:
                return None
            return Bucket(kind="range", lower=lo, upper=hi)

        m = re.search(r"exactly\s+" + _NUM + r"\s*°", t)
        if m:
            v = float(m.group(1))
            return Bucket(kind="exact", lower=v, upper=v)

        # Question form "be 90°F on ..." — single value, exact bucket.
        m = re.search(r"\bbe\s+" + _NUM + r"\s*°\s*[fc]\b", t)
        if m:
            v = float(m.group(1))
            return Bucket(kind="exact", lower=v, upper=v)
    return None


def _find_date(text: str, end_date_hint: Optional[datetime]) -> tuple[Optional[date], Optional[str]]:
    matches = list(
        re.finditer(
            r"\b(january|february|march|april|may|june|july|august|september|october|november|december)"
            r"\s+(\d{1,2})(?:\s*,?\s*(\d{4}))?",
            text,
            re.IGNORECASE,
        )
    )
    if not matches:
        return None, "no measurement date found"
    # Prefer a mention that carries an explicit year (question text usually
    # omits it, the description usually spells it out).
    m = next((x for x in matches if x.group(3)), matches[0])
    month = MONTHS[m.group(1).lower()]
    day = int(m.group(2))
    if m.group(3):
        year = int(m.group(3))
    elif end_date_hint is not None:
        # Year omitted in text — take it from the market's end date, which for
        # ≤3-day markets is in the same or adjacent year. Pick the candidate
        # year whose date lands closest to the hint.
        candidates = []
        for y in (end_date_hint.year - 1, end_date_hint.year, end_date_hint.year + 1):
            try:
                d = date(y, month, day)
            except ValueError:
                continue
            candidates.append((abs((d - end_date_hint.date()).days), d))
        if not candidates:
            return None, f"invalid calendar date: month={month} day={day}"
        candidates.sort()
        return candidates[0][1], None
    else:
        return None, "date found but year missing and no end-date hint available"
    try:
        return date(year, month, day), None
    except ValueError:
        return None, f"invalid calendar date: {year}-{month}-{day}"


def _find_resolution_source(text: str) -> Optional[Literal["NWS_CLI", "METAR", "NWS_TIMESERIES"]]:
    low = text.lower()
    has_metar = "metar" in low
    has_cli = (
        "climate report" in low
        or "climatological report" in low
        or "product=cli" in low
        or re.search(r"\bCLI\b", text) is not None
    )
    has_timeseries = "wrh/timeseries" in low or "weather.gov/wrh" in low

    hits = {s for s, present in (("NWS_CLI", has_cli), ("METAR", has_metar), ("NWS_TIMESERIES", has_timeseries)) if present}
    if len(hits) == 1:
        return hits.pop()
    # None mentioned, or more than one distinct product referenced → ambiguous.
    # "National Weather Service" alone does not specify which product resolves
    # the market.
    return None


def _find_rounding(text: str) -> Literal["as_reported", "nearest_integer"]:
    if re.search(r"round(?:ed|ing)?\s+to\s+the\s+nearest", text, re.IGNORECASE):
        return "nearest_integer"
    # Live Polymarket wording: "measures temperatures to whole degrees
    # Fahrenheit ... this is the level of precision that will be used when
    # resolving the market." — a whole-degree resolution precision, i.e. the
    # continuous reading is rounded to the nearest whole unit.
    if re.search(r"measures?\s+temperatures?\s+to\s+(?:whole|the\s+nearest\s+\w+)\s+degrees", text, re.IGNORECASE):
        return "nearest_integer"
    return "as_reported"


def parse_rules(
    question: str,
    description: str,
    outcome: str = "",
    end_date_hint: Optional[datetime] = None,
) -> ParseResult:
    reasons: list[str] = []
    full = f"{question}\n{description}"

    station, why = _find_station(full)
    if station is None:
        reasons.append(f"station: {why}")

    metric = _find_metric(full)
    if metric is None:
        reasons.append("metric: neither 'highest temperature' nor 'lowest temperature' found unambiguously")

    unit = _find_unit(full)
    if unit is None:
        reasons.append("unit: °F/°C not found unambiguously")

    bucket = _find_bucket(question, outcome, description)
    if bucket is None:
        reasons.append("bucket: no threshold/range/exact temperature pattern found")

    measurement_date, date_why = _find_date(full, end_date_hint)
    if measurement_date is None:
        reasons.append(f"date: {date_why}")

    source = _find_resolution_source(full)
    if source is None:
        reasons.append("resolution source: not unambiguously one of NWS CLI report / METAR / NWS regional timeseries")

    if reasons:
        return ParseResult(ok=False, unparseable_reasons=reasons)

    assert station is not None and metric is not None and unit is not None
    assert bucket is not None and measurement_date is not None and source is not None
    return ParseResult(
        ok=True,
        rules=MarketRules(
            station=station,
            timezone=STATIONS[station].timezone,
            metric=metric,
            unit=unit,
            bucket=bucket,
            rounding=_find_rounding(full),
            resolution_source=source,
            measurement_date=measurement_date,
        ),
    )

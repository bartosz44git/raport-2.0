import json
from datetime import datetime
from pathlib import Path

import pytest

from market.rules import parse_rules

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "descriptions.json").read_text())
CASES = [c for c in FIXTURES["cases"] if c.get("expected")]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_fixture_descriptions(case):
    hint = datetime.fromisoformat(case["end_date_hint"]) if case.get("end_date_hint") else None
    result = parse_rules(
        question=case["question"],
        description=case["description"],
        outcome=case.get("outcome", ""),
        end_date_hint=hint,
    )
    exp = case["expected"]
    assert result.ok == exp["ok"], f"reasons: {result.unparseable_reasons}"
    if not exp["ok"]:
        assert result.rules is None
        joined = " | ".join(result.unparseable_reasons)
        assert exp["reason_contains"] in joined
        return
    r = result.rules
    assert r.station == exp["station"]
    assert r.metric == exp["metric"]
    assert r.unit == exp["unit"]
    assert r.bucket.kind == exp["bucket_kind"]
    assert r.bucket.lower == exp["lower"]
    assert r.bucket.upper == exp["upper"]
    assert r.resolution_source == exp["resolution_source"]
    assert r.measurement_date.isoformat() == exp["measurement_date"]


def test_chicago_ohare_vs_midway_disambiguation():
    q = "Will the highest temperature in Chicago be 85°F or higher on August 27?"
    desc = (
        "Resolves per the highest temperature recorded at Chicago O'Hare (KORD) "
        "for August 27, 2025 per the NWS daily climate report (product=CLI)."
    )
    res = parse_rules(q, desc)
    assert res.ok and res.rules.station == "KORD"


def test_conflicting_stations_unparseable():
    q = "Will the highest temperature in Chicago be 85°F or higher on August 27?"
    desc = (
        "Recorded at Midway (KMDW) or O'Hare (KORD) for August 27, 2025 "
        "per the NWS daily climate report (product=CLI)."
    )
    res = parse_rules(q, desc)
    assert not res.ok
    assert any("multiple station" in r for r in res.unparseable_reasons)


def test_metar_source_detected():
    q = "Will the highest temperature in NYC be 90°F on August 28?"
    desc = (
        "Resolves per the highest temperature recorded at Central Park (KNYC) on "
        "August 28, 2025, exactly 90°F, based on METAR observations."
    )
    res = parse_rules(q, desc)
    assert res.ok and res.rules.resolution_source == "METAR"


def test_celsius_unit():
    q = "Will the highest temperature in Miami be 32°C or higher on August 28?"
    desc = (
        "Resolves per the highest temperature at Miami International Airport (KMIA) "
        "for August 28, 2025 per the NWS daily climate report (product=CLI), in °C."
    )
    res = parse_rules(q, desc)
    assert res.ok and res.rules.unit == "C"
    assert res.rules.bucket.kind == "threshold_above" and res.rules.bucket.lower == 32.0


def test_missing_date_unparseable():
    q = "Will the highest temperature in NYC be 90°F today?"
    desc = "Recorded at Central Park (KNYC) per the NWS daily climate report (product=CLI)."
    res = parse_rules(q, desc)
    assert not res.ok
    assert any(r.startswith("date:") for r in res.unparseable_reasons)


def test_timezones_assigned_from_station():
    q = "Will the highest temperature in LA be 79°F or below on August 28?"
    desc = (
        "Recorded at Los Angeles International Airport (KLAX) for August 28, 2025 "
        "per the NWS daily climate report (product=CLI)."
    )
    res = parse_rules(q, desc)
    assert res.ok and res.rules.timezone == "America/Los_Angeles"

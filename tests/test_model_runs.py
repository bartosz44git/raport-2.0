from datetime import datetime, timezone

from weather.ensemble import EnsembleFetch, EnsembleMember
from weather.model_runs import fingerprint_models


def _fetch(temps: dict[str, float]) -> EnsembleFetch:
    return EnsembleFetch(
        station="KLGA",
        fetched_at_utc=datetime.now(timezone.utc),
        members=[
            EnsembleMember(
                model="ecmwf",
                member="01",
                valid_time_utc=datetime(2026, 8, 28, 12, tzinfo=timezone.utc),
                temperature_c=temps["ecmwf"],
            ),
            EnsembleMember(
                model="gfs",
                member="01",
                valid_time_utc=datetime(2026, 8, 28, 12, tzinfo=timezone.utc),
                temperature_c=temps["gfs"],
            ),
        ],
    )


def test_identical_data_produces_identical_fingerprint():
    f1 = _fetch({"ecmwf": 20.0, "gfs": 21.0})
    f2 = _fetch({"ecmwf": 20.0, "gfs": 21.0})
    fp1 = fingerprint_models(f1)
    fp2 = fingerprint_models(f2)
    assert fp1["ecmwf"].fingerprint == fp2["ecmwf"].fingerprint
    assert fp1["gfs"].fingerprint == fp2["gfs"].fingerprint


def test_changed_model_value_changes_only_that_models_fingerprint():
    f1 = _fetch({"ecmwf": 20.0, "gfs": 21.0})
    f2 = _fetch({"ecmwf": 20.5, "gfs": 21.0})  # only ecmwf changed -> new run for ecmwf
    fp1 = fingerprint_models(f1)
    fp2 = fingerprint_models(f2)
    assert fp1["ecmwf"].fingerprint != fp2["ecmwf"].fingerprint
    assert fp1["gfs"].fingerprint == fp2["gfs"].fingerprint


def test_fingerprint_reports_correct_member_hour_count():
    f1 = _fetch({"ecmwf": 20.0, "gfs": 21.0})
    fp1 = fingerprint_models(f1)
    assert fp1["ecmwf"].n_members_hours == 1
    assert fp1["gfs"].n_members_hours == 1

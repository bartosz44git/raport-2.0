"""Model-run change detection.

Open-Meteo's public ensemble API exposes no model-run initialization
timestamp anywhere in its response — verified live 2026-08-28 against both
ensemble-api.open-meteo.com/v1/ensemble and api.open-meteo.com/v1/forecast,
and against the raw HTTP response headers (no cache/Last-Modified data is
exposed either). The documentation site itself (open-meteo.com) is outside
this environment's network allowlist, so this was confirmed by direct API
inspection rather than by reading docs.

Given that real constraint, "new run published" is detected the only way the
actual API allows: by fingerprinting the full set of (member, valid_time,
temperature) triples returned per model on each fetch. When a model's
fingerprint changes between two fetches for the same station, the underlying
run has changed, and we record an immutable model_run_events row stamped
with the DETECTION time (not a true run-init time, which the API does not
provide). GFS/ECMWF/ICON/GEM publication cadence (4x/2x/2x/~4x per day)
determines polling frequency in the Phase 5 event loop, not this detector.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from pydantic import BaseModel

from weather.ensemble import EnsembleFetch


class ModelRunFingerprint(BaseModel):
    station: str
    model: str
    fingerprint: str
    n_members_hours: int
    detected_at_utc: datetime


def fingerprint_models(fetch: EnsembleFetch, decimals: int = 2) -> dict[str, ModelRunFingerprint]:
    """One fingerprint per model in this fetch, hashing every
    (member, valid_time, rounded temperature) triple actually returned."""
    by_model: dict[str, list[str]] = {}
    for m in fetch.members:
        by_model.setdefault(m.model, []).append(
            f"{m.member}|{m.valid_time_utc.isoformat()}|{round(m.temperature_c, decimals)}"
        )
    now = datetime.now(timezone.utc)
    out: dict[str, ModelRunFingerprint] = {}
    for model, rows in by_model.items():
        rows.sort()
        digest = hashlib.sha256("\n".join(rows).encode()).hexdigest()
        out[model] = ModelRunFingerprint(
            station=fetch.station,
            model=model,
            fingerprint=digest,
            n_members_hours=len(rows),
            detected_at_utc=now,
        )
    return out

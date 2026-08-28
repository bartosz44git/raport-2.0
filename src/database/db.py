"""SQLite persistence. All writes are append-only snapshots (immutable rows)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from utils.config import settings

_SCHEMA = """
CREATE TABLE IF NOT EXISTS market_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fetched_at_utc TEXT NOT NULL,
    market_id TEXT NOT NULL,
    condition_id TEXT,
    event_id TEXT,
    event_title TEXT,
    question TEXT,
    description TEXT,
    resolution_source_raw TEXT,
    end_date_utc TEXT,
    outcomes_json TEXT,
    outcome_prices_json TEXT,
    token_ids_json TEXT,
    best_bid REAL,
    best_ask REAL,
    spread REAL,
    liquidity REAL,
    volume REAL,
    rules_json TEXT,
    unparseable INTEGER NOT NULL,
    unparseable_reasons_json TEXT,
    within_horizon INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS nws_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station TEXT NOT NULL,
    obs_timestamp_utc TEXT NOT NULL,
    temperature_c REAL,
    raw_message TEXT,
    fetched_at_utc TEXT NOT NULL,
    UNIQUE(station, obs_timestamp_utc, fetched_at_utc)
);

CREATE TABLE IF NOT EXISTS metar_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station TEXT NOT NULL,
    obs_timestamp_utc TEXT NOT NULL,
    temperature_c REAL,
    raw_metar TEXT,
    fetched_at_utc TEXT NOT NULL,
    UNIQUE(station, obs_timestamp_utc, fetched_at_utc)
);

-- One row per ensemble member per valid hour per fetch. Immutable: a later
-- fetch of the same (station, model, member, valid_time) is a NEW row, never
-- an update, so the full forecast history — including superseded runs — is
-- preserved for forward validation.
CREATE TABLE IF NOT EXISTS ensemble_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station TEXT NOT NULL,
    model TEXT NOT NULL,
    member TEXT NOT NULL,
    valid_time_utc TEXT NOT NULL,
    temperature_c REAL NOT NULL,
    fetch_batch_id TEXT NOT NULL,
    fetched_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ensemble_lookup ON ensemble_members(station, model, fetched_at_utc);

-- One row per detected model-run CHANGE (fingerprint diff), not per poll.
-- See weather/model_runs.py for why this is fingerprint-based rather than
-- keyed on a true run-init timestamp (Open-Meteo's public API exposes none).
CREATE TABLE IF NOT EXISTS model_run_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station TEXT NOT NULL,
    model TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    previous_fingerprint TEXT,
    n_members_hours INTEGER NOT NULL,
    detected_at_utc TEXT NOT NULL
);
"""


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or settings.db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    return conn


def insert_market_snapshot(conn: sqlite3.Connection, row: dict[str, Any]) -> None:
    conn.execute(
        """INSERT INTO market_snapshots
           (fetched_at_utc, market_id, condition_id, event_id, event_title,
            question, description, resolution_source_raw, end_date_utc,
            outcomes_json, outcome_prices_json, token_ids_json,
            best_bid, best_ask, spread, liquidity, volume,
            rules_json, unparseable, unparseable_reasons_json, within_horizon)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            utcnow_iso(),
            row["market_id"],
            row.get("condition_id"),
            row.get("event_id"),
            row.get("event_title"),
            row.get("question"),
            row.get("description"),
            row.get("resolution_source_raw"),
            row.get("end_date_utc"),
            json.dumps(row.get("outcomes")),
            json.dumps(row.get("outcome_prices")),
            json.dumps(row.get("token_ids")),
            row.get("best_bid"),
            row.get("best_ask"),
            row.get("spread"),
            row.get("liquidity"),
            row.get("volume"),
            json.dumps(row.get("rules")) if row.get("rules") is not None else None,
            1 if row["unparseable"] else 0,
            json.dumps(row.get("unparseable_reasons") or []),
            1 if row["within_horizon"] else 0,
        ),
    )
    conn.commit()


def insert_nws_observations(conn: sqlite3.Connection, station: str, obs: list[Any]) -> int:
    n = 0
    for o in obs:
        cur = conn.execute(
            """INSERT OR IGNORE INTO nws_observations
               (station, obs_timestamp_utc, temperature_c, raw_message, fetched_at_utc)
               VALUES (?,?,?,?,?)""",
            (station, o.obs_timestamp_utc.isoformat(), o.temperature_c, o.raw_message, o.fetched_at_utc.isoformat()),
        )
        n += cur.rowcount
    conn.commit()
    return n


def insert_metar_observations(conn: sqlite3.Connection, station: str, obs: list[Any]) -> int:
    for o in obs:
        conn.execute(
            """INSERT OR IGNORE INTO metar_observations
               (station, obs_timestamp_utc, temperature_c, raw_metar, fetched_at_utc)
               VALUES (?,?,?,?,?)""",
            (station, o.obs_timestamp_utc.isoformat(), o.temperature_c, o.raw_metar, o.fetched_at_utc.isoformat()),
        )
    conn.commit()
    return len(obs)


def insert_ensemble_members(
    conn: sqlite3.Connection, station: str, fetch_batch_id: str, fetched_at_utc: datetime, members: list[Any]
) -> int:
    fetched_iso = fetched_at_utc.isoformat()
    conn.executemany(
        """INSERT INTO ensemble_members
           (station, model, member, valid_time_utc, temperature_c, fetch_batch_id, fetched_at_utc)
           VALUES (?,?,?,?,?,?,?)""",
        [
            (station, m.model, m.member, m.valid_time_utc.isoformat(), m.temperature_c, fetch_batch_id, fetched_iso)
            for m in members
        ],
    )
    conn.commit()
    return len(members)


def get_previous_ensemble_fetch(conn: sqlite3.Connection, station: str, exclude_batch_id: str) -> Optional[Any]:
    """Reconstruct the most recent OTHER ensemble fetch for this station (any
    fetch_batch_id other than `exclude_batch_id`), for S2's before/after
    comparison across separate CLI invocations. Returns None if this is the
    first fetch ever stored for the station."""
    from weather.ensemble import EnsembleFetch, EnsembleMember  # local import: avoid a weather->database->weather cycle

    row = conn.execute(
        """SELECT fetch_batch_id, fetched_at_utc FROM ensemble_members
           WHERE station = ? AND fetch_batch_id != ?
           ORDER BY fetched_at_utc DESC LIMIT 1""",
        (station, exclude_batch_id),
    ).fetchone()
    if row is None:
        return None
    batch_id, fetched_at_utc = row
    rows = conn.execute(
        """SELECT model, member, valid_time_utc, temperature_c FROM ensemble_members
           WHERE station = ? AND fetch_batch_id = ?""",
        (station, batch_id),
    ).fetchall()
    members = [
        EnsembleMember(model=model, member=member, valid_time_utc=datetime.fromisoformat(vt), temperature_c=temp)
        for model, member, vt, temp in rows
    ]
    return EnsembleFetch(station=station, fetched_at_utc=datetime.fromisoformat(fetched_at_utc), members=members)


def get_last_model_fingerprint(conn: sqlite3.Connection, station: str, model: str) -> Optional[str]:
    row = conn.execute(
        """SELECT fingerprint FROM model_run_events
           WHERE station = ? AND model = ?
           ORDER BY detected_at_utc DESC LIMIT 1""",
        (station, model),
    ).fetchone()
    return row[0] if row else None


def insert_model_run_event(
    conn: sqlite3.Connection,
    station: str,
    model: str,
    fingerprint: str,
    previous_fingerprint: Optional[str],
    n_members_hours: int,
    detected_at_utc: datetime,
) -> None:
    conn.execute(
        """INSERT INTO model_run_events
           (station, model, fingerprint, previous_fingerprint, n_members_hours, detected_at_utc)
           VALUES (?,?,?,?,?,?)""",
        (station, model, fingerprint, previous_fingerprint, n_members_hours, detected_at_utc.isoformat()),
    )
    conn.commit()

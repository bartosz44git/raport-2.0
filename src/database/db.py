"""SQLite persistence. All writes are append-only snapshots (immutable rows)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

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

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

-- One row per (market, mechanism) evaluation per loop cycle. Written at
-- DECISION time, before the market can possibly resolve -- forward
-- validation (monitoring/validation.py) reads these rows and compares them
-- against a LATER-fetched resolution outcome, so look-ahead is impossible
-- by construction: the snapshot's content can never depend on information
-- that did not exist yet when it was written.
CREATE TABLE IF NOT EXISTS decision_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_at_utc TEXT NOT NULL,
    market_id TEXT NOT NULL,
    condition_id TEXT,
    mechanism TEXT NOT NULL,
    station TEXT NOT NULL,
    question TEXT,
    measurement_date TEXT NOT NULL,
    bucket_json TEXT NOT NULL,
    unit TEXT NOT NULL,
    rounding TEXT NOT NULL,
    metric TEXT NOT NULL,
    running_extreme_json TEXT,
    ensemble_fetched_at_utc TEXT,
    n_models_used INTEGER,
    order_book_yes_json TEXT,
    order_book_no_json TEXT,
    p_model REAL NOT NULL,
    locked INTEGER NOT NULL,
    price REAL,
    edge_gross REAL,
    cost REAL,
    edge_net REAL,
    confidence REAL,
    action TEXT,
    decision TEXT NOT NULL,
    reason TEXT NOT NULL,
    order_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_snapshots_market ON decision_snapshots(market_id, mechanism);

CREATE TABLE IF NOT EXISTS paper_orders (
    order_id TEXT PRIMARY KEY,
    market_id TEXT NOT NULL,
    condition_id TEXT,
    token_id TEXT NOT NULL,
    mechanism TEXT NOT NULL,
    side TEXT NOT NULL,
    order_type TEXT NOT NULL,
    limit_price REAL,
    size REAL NOT NULL,
    filled_size REAL NOT NULL,
    avg_fill_price REAL,
    fee_paid_usdc REAL NOT NULL,
    status TEXT NOT NULL,
    placed_at_utc TEXT NOT NULL,
    market_end_utc TEXT NOT NULL,
    base_fee_bps INTEGER NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settlements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL,
    settled_at_utc TEXT NOT NULL,
    won INTEGER NOT NULL,
    payout_usdc REAL NOT NULL,
    cost_usdc REAL NOT NULL,
    fee_usdc REAL NOT NULL,
    pnl_usdc REAL NOT NULL,
    UNIQUE(order_id)
);

-- One row per completed loop cycle (monitoring/loop.py) -- the real time
-- series behind a bankroll/exposure/activity chart. Written once at the end
-- of each cycle; never updated afterward.
CREATE TABLE IF NOT EXISTS loop_cycles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_no INTEGER NOT NULL,
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT NOT NULL,
    markets_evaluated INTEGER NOT NULL,
    s1_signals INTEGER NOT NULL,
    s2_signals INTEGER NOT NULL,
    s3_signals INTEGER NOT NULL,
    orders_placed INTEGER NOT NULL,
    orders_filled INTEGER NOT NULL,
    orders_expired INTEGER NOT NULL,
    settlements INTEGER NOT NULL,
    bankroll REAL NOT NULL,
    open_exposure REAL NOT NULL,
    realized_pnl_today REAL NOT NULL,
    kill_switch INTEGER NOT NULL
);

-- One row per detected model run, updated once the market price is observed
-- to have reacted (or left NULL while still awaiting a reaction) -- the S2
-- price-reaction-lag histogram in app.report reads this table.
CREATE TABLE IF NOT EXISTS model_run_reactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station TEXT NOT NULL,
    model TEXT NOT NULL,
    market_id TEXT NOT NULL,
    detected_at_utc TEXT NOT NULL,
    price_at_detection REAL NOT NULL,
    price_reacted_at_utc TEXT,
    lag_seconds REAL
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


def insert_decision_snapshot(conn: sqlite3.Connection, row: dict[str, Any]) -> None:
    conn.execute(
        """INSERT INTO decision_snapshots
           (snapshot_at_utc, market_id, condition_id, mechanism, station, question, measurement_date,
            bucket_json, unit, rounding, metric, running_extreme_json, ensemble_fetched_at_utc,
            n_models_used, order_book_yes_json, order_book_no_json, p_model, locked, price,
            edge_gross, cost, edge_net, confidence, action, decision, reason, order_id)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            utcnow_iso(),
            row["market_id"],
            row.get("condition_id"),
            row["mechanism"],
            row["station"],
            row.get("question"),
            row["measurement_date"],
            json.dumps(row["bucket"]),
            row["unit"],
            row["rounding"],
            row["metric"],
            json.dumps(row.get("running_extreme")) if row.get("running_extreme") is not None else None,
            row.get("ensemble_fetched_at_utc"),
            row.get("n_models_used"),
            json.dumps(row.get("order_book_yes")) if row.get("order_book_yes") is not None else None,
            json.dumps(row.get("order_book_no")) if row.get("order_book_no") is not None else None,
            row["p_model"],
            1 if row["locked"] else 0,
            row.get("price"),
            row.get("edge_gross"),
            row.get("cost"),
            row.get("edge_net"),
            row.get("confidence"),
            row.get("action"),
            row["decision"],
            row["reason"],
            row.get("order_id"),
        ),
    )
    conn.commit()


def upsert_paper_order(conn: sqlite3.Connection, order: Any) -> None:
    conn.execute(
        """INSERT INTO paper_orders
           (order_id, market_id, condition_id, token_id, mechanism, side, order_type, limit_price, size,
            filled_size, avg_fill_price, fee_paid_usdc, status, placed_at_utc, market_end_utc, base_fee_bps,
            updated_at_utc)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(order_id) DO UPDATE SET
             filled_size=excluded.filled_size, avg_fill_price=excluded.avg_fill_price,
             fee_paid_usdc=excluded.fee_paid_usdc, status=excluded.status, updated_at_utc=excluded.updated_at_utc""",
        (
            order.order_id, order.market_id, order.condition_id, order.token_id, order.mechanism, order.side,
            order.order_type, order.limit_price, order.size, order.filled_size, order.avg_fill_price,
            order.fee_paid_usdc, order.status, order.placed_at_utc.isoformat(), order.market_end_utc.isoformat(),
            order.base_fee_bps, utcnow_iso(),
        ),
    )
    conn.commit()


def has_existing_order(conn: sqlite3.Connection, market_id: str, mechanism: str) -> bool:
    """True if a non-dead order already exists for this (market, mechanism) --
    used to stop the loop from re-entering the same position every cycle a
    signal keeps firing. EXPIRED/CANCELLED orders don't block a fresh entry."""
    row = conn.execute(
        """SELECT 1 FROM paper_orders WHERE market_id = ? AND mechanism = ?
           AND status NOT IN ('EXPIRED','CANCELLED') LIMIT 1""",
        (market_id, mechanism),
    ).fetchone()
    return row is not None


def get_open_paper_orders(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM paper_orders WHERE status IN ('OPEN','PARTIALLY_FILLED')"
    ).fetchall()
    cols = [d[0] for d in conn.execute("SELECT * FROM paper_orders LIMIT 0").description]
    return [dict(zip(cols, r)) for r in rows]


def get_trackable_paper_orders(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every order that still needs in-process tracking after a restart:
    not yet fully resolved (OPEN/PARTIALLY_FILLED, for continued fill
    polling) or holding filled shares not yet settled (FILLED, or
    EXPIRED-with-a-partial-fill, for settlement polling). Each hourly
    `app.loop` invocation is a fresh process with empty in-memory state, so
    without this, any order surviving past the burst that placed it would
    never be looked at again."""
    settled_ids = get_settled_order_ids(conn)
    rows = conn.execute(
        "SELECT * FROM paper_orders WHERE status IN ('OPEN','PARTIALLY_FILLED') OR filled_size > 0"
    ).fetchall()
    cols = [d[0] for d in conn.execute("SELECT * FROM paper_orders LIMIT 0").description]
    orders = [dict(zip(cols, r)) for r in rows]
    return [o for o in orders if o["order_id"] not in settled_ids]


def get_settlement_history(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Past settlements in chronological order, for replaying bankroll/
    drawdown state into a fresh RiskManager after a process restart."""
    rows = conn.execute(
        "SELECT settled_at_utc, cost_usdc, pnl_usdc FROM settlements ORDER BY settled_at_utc ASC"
    ).fetchall()
    return [{"settled_at_utc": r[0], "cost_usdc": r[1], "pnl_usdc": r[2]} for r in rows]


def insert_settlement(conn: sqlite3.Connection, settlement: Any, order_id: str) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO settlements (order_id, settled_at_utc, won, payout_usdc, cost_usdc, fee_usdc, pnl_usdc)
           VALUES (?,?,?,?,?,?,?)""",
        (
            order_id, utcnow_iso(), 1 if settlement.won else 0, settlement.payout_usdc, settlement.cost_usdc,
            settlement.fee_usdc, settlement.pnl_usdc,
        ),
    )
    conn.commit()


def get_settled_order_ids(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT order_id FROM settlements").fetchall()}


def insert_loop_cycle(conn: sqlite3.Connection, row: dict[str, Any]) -> None:
    conn.execute(
        """INSERT INTO loop_cycles
           (cycle_no, started_at_utc, finished_at_utc, markets_evaluated, s1_signals, s2_signals, s3_signals,
            orders_placed, orders_filled, orders_expired, settlements, bankroll, open_exposure,
            realized_pnl_today, kill_switch)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            row["cycle_no"], row["started_at_utc"], row["finished_at_utc"], row["markets_evaluated"],
            row["s1_signals"], row["s2_signals"], row["s3_signals"], row["orders_placed"], row["orders_filled"],
            row["orders_expired"], row["settlements"], row["bankroll"], row["open_exposure"],
            row["realized_pnl_today"], 1 if row["kill_switch"] else 0,
        ),
    )
    conn.commit()


def get_loop_cycles(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM loop_cycles ORDER BY id").fetchall()
    cols = [d[0] for d in conn.execute("SELECT * FROM loop_cycles LIMIT 0").description]
    return [dict(zip(cols, r)) for r in rows]


def insert_model_run_reaction(
    conn: sqlite3.Connection, station: str, model: str, market_id: str, detected_at_utc: datetime, price_at_detection: float
) -> int:
    cur = conn.execute(
        """INSERT INTO model_run_reactions (station, model, market_id, detected_at_utc, price_at_detection)
           VALUES (?,?,?,?,?)""",
        (station, model, market_id, detected_at_utc.isoformat(), price_at_detection),
    )
    conn.commit()
    return cur.lastrowid


def mark_model_run_reacted(conn: sqlite3.Connection, reaction_id: int, reacted_at_utc: datetime, lag_seconds: float) -> None:
    conn.execute(
        "UPDATE model_run_reactions SET price_reacted_at_utc = ?, lag_seconds = ? WHERE id = ?",
        (reacted_at_utc.isoformat(), lag_seconds, reaction_id),
    )
    conn.commit()


def get_pending_model_run_reactions(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM model_run_reactions WHERE lag_seconds IS NULL").fetchall()
    cols = [d[0] for d in conn.execute("SELECT * FROM model_run_reactions LIMIT 0").description]
    return [dict(zip(cols, r)) for r in rows]

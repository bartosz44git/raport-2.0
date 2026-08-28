"""Live signal-generation engine: ties market discovery + live weather + live
order books together and runs S1/S3 on every tradeable market, plus an
informational S2 delta comparison against the previous scan's ensemble data.

S2 cannot emit a real trading signal from a single scan: it needs a genuine
price-history snapshot from *before* the run was detected, which only
Phase 5's continuous event loop can maintain (see signals/s2_modelrun.py's
module docstring). What this engine CAN do honestly on live, single-shot
data is show the P_model delta between this scan's ensemble fetch and the
previous one stored in SQLite (if any) for the same station/model — that is
real computation on real data, just not gated into a trading signal.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from database.db import (
    connect,
    get_previous_ensemble_fetch,
    insert_ensemble_members,
    insert_metar_observations,
    insert_model_run_event,
    insert_nws_observations,
)
from market.clob import ClobClient, OrderBook
from market.discovery import discover
from market.rules import MarketRules
from model.bucket_probability import estimate_bucket_probability
from signals.common import Signal
from signals.s1_lockin import generate_s1_signal
from signals.s3_tail import generate_s3_signal
from utils.stations import STATIONS
from weather.current_extreme import compute_running_extreme
from weather.ensemble import EnsembleClient, EnsembleFetch
from weather.metar import MetarClient
from weather.model_runs import fingerprint_models
from weather.nws import NWSClient

_BOOK_CONCURRENCY = 8
_S3_MIN_LIQUIDITY = 500.0


@dataclass
class MarketOutcome:
    market_id: str
    question: str
    station: str
    s1_signal: Optional[Signal]
    s1_note: str
    s3_signal: Optional[Signal]
    s3_note: str
    s2_delta_note: str


@dataclass
class ScanResult:
    outcomes: list[MarketOutcome] = field(default_factory=list)


async def run_signal_scan() -> ScanResult:
    conn = connect()
    nws = NWSClient()
    metar = MetarClient()
    ens = EnsembleClient()
    clob = ClobClient()
    sem = asyncio.Semaphore(_BOOK_CONCURRENCY)
    try:
        markets = await discover()
        tradeable = [m for m in markets if not m["unparseable"] and m["within_horizon"] and len(m["token_ids"]) >= 2]

        stations_needed = {m["rules"]["station"] for m in tradeable}
        station_data: dict[str, dict] = {}

        for icao in stations_needed:
            st = STATIONS[icao]
            obs = await nws.get_observations(icao, limit=100)
            insert_nws_observations(conn, icao, obs)
            metar_obs = await metar.get_recent(icao, hours=6)
            insert_metar_observations(conn, icao, metar_obs)  # stored for provenance; not consumed by S1/S3 below

            fetch = await ens.fetch(icao, st.lat, st.lon, forecast_days=3)
            batch_id = str(uuid.uuid4())
            prev_fetch: Optional[EnsembleFetch] = get_previous_ensemble_fetch(conn, icao, exclude_batch_id=batch_id)
            insert_ensemble_members(conn, icao, batch_id, fetch.fetched_at_utc, fetch.members)

            fps = fingerprint_models(fetch)
            for model, fp in fps.items():
                insert_model_run_event(conn, icao, model, fp.fingerprint, None, fp.n_members_hours, fp.detected_at_utc)

            station_data[icao] = {"obs": obs, "ensemble": fetch, "prev_ensemble": prev_fetch}

        async def fetch_books(token_ids: list[str]) -> tuple[OrderBook, OrderBook]:
            async with sem:
                yes_book = await clob.get_book(str(token_ids[0]))
                no_book = await clob.get_book(str(token_ids[1]))
                return yes_book, no_book

        as_of = datetime.now(timezone.utc)
        result = ScanResult()
        for m in tradeable:
            rules = MarketRules.model_validate(m["rules"])
            icao = rules.station
            sdata = station_data[icao]
            running = compute_running_extreme(
                icao, sdata["obs"], rules.metric, rules.timezone, rules.measurement_date,
                rules.window_local_start, rules.window_local_end, as_of_utc=as_of,
            )
            yes_book, no_book = await fetch_books(m["token_ids"])

            s1_signal, est1 = generate_s1_signal(
                m["market_id"], m["condition_id"], m["question"], rules, running, sdata["ensemble"],
                yes_book, no_book, as_of_utc=as_of,
            )
            s1_note = "SIGNAL" if s1_signal else f"no edge: p_model={est1.p_model:.4f}; {est1.reason}"

            liquidity = m.get("liquidity")
            s3_signal, est3 = generate_s3_signal(
                m["market_id"], m["condition_id"], m["question"], rules, running, sdata["ensemble"],
                yes_book, no_book, liquidity, as_of_utc=as_of,
            )
            if s3_signal:
                s3_note = "SIGNAL"
            elif liquidity is None or liquidity < _S3_MIN_LIQUIDITY:
                s3_note = f"no signal: liquidity ${liquidity} below ${_S3_MIN_LIQUIDITY:.0f} floor"
            else:
                s3_note = f"no signal: p_model={est3.p_model:.4f} not in tail, or opposite-side ask below threshold"

            prev_fetch = sdata["prev_ensemble"]
            if prev_fetch is None:
                s2_note = "no prior ensemble fetch stored for this station yet (first scan) -- nothing to compare"
            else:
                est_before = estimate_bucket_probability(rules, running, prev_fetch, as_of)
                est_after = estimate_bucket_probability(rules, running, sdata["ensemble"], as_of)
                delta = est_after.p_model - est_before.p_model
                s2_note = (
                    f"P_model {est_before.p_model:.4f} -> {est_after.p_model:.4f} (delta={delta:+.4f}) "
                    f"since prior stored fetch ({prev_fetch.fetched_at_utc.isoformat()}); informational only -- "
                    f"emitting a real S2 trading signal requires the Phase 5 continuous price history "
                    f"(see signals/s2_modelrun.py)."
                )

            result.outcomes.append(
                MarketOutcome(m["market_id"], m["question"], icao, s1_signal, s1_note, s3_signal, s3_note, s2_note)
            )

        return result
    finally:
        await nws.aclose()
        await metar.aclose()
        await ens.aclose()
        await clob.aclose()
        conn.close()

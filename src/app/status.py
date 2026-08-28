"""CLI: python -m app.status

For each of the 4 tradeable stations (KLGA/KORD/KLAX/KMIA), fetches live:
  - NWS station observations (api.weather.gov) + METAR (aviationweather.gov),
    and computes the running max/min for the station's current local day;
  - Open-Meteo ensemble forecast (ECMWF/GFS/ICON/GEM), and computes per-member
    daily-extreme quantiles for the current local day.
All fetched rows are persisted as immutable snapshots in SQLite. Model-run
changes are detected by fingerprint diff (see weather/model_runs.py) against
the last stored fingerprint per (station, model).

No stubs: any network/API failure raises and is shown, never silently
swallowed.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from database.db import (
    connect,
    get_last_model_fingerprint,
    insert_ensemble_members,
    insert_metar_observations,
    insert_model_run_event,
    insert_nws_observations,
)
from utils.stations import STATIONS
from weather.current_extreme import compute_running_extreme
from weather.ensemble import EnsembleClient
from weather.ensemble_extreme import compute_member_daily_extremes, quantiles_c
from weather.metar import MetarClient
from weather.model_runs import fingerprint_models
from weather.nws import NWSClient

STATION_ICAOS = ["KLGA", "KORD", "KLAX", "KMIA"]


def c_to_f(c: float) -> float:
    return c * 9 / 5 + 32


async def run_station(nws: NWSClient, metar: MetarClient, ens: EnsembleClient, conn, icao: str) -> None:
    st = STATIONS[icao]
    print(f"\n{'=' * 70}\n{icao} — {st.name} ({st.city}, tz={st.timezone})\n{'=' * 70}")

    # --- Observations ---
    nws_obs = await nws.get_observations(icao, limit=100)
    n_new = insert_nws_observations(conn, icao, nws_obs)
    print(f"NWS observations: fetched {len(nws_obs)}, {n_new} new rows stored.")
    if nws_obs:
        latest = max(nws_obs, key=lambda o: o.obs_timestamp_utc)
        print(f"  latest: {latest.obs_timestamp_utc.isoformat()}  temp={latest.temperature_c}°C")

    metar_obs = await metar.get_recent(icao, hours=6)
    insert_metar_observations(conn, icao, metar_obs)
    print(f"METAR observations: fetched {len(metar_obs)} (last 6h).")
    if metar_obs:
        latest_m = max(metar_obs, key=lambda o: o.obs_timestamp_utc)
        print(f"  latest: {latest_m.obs_timestamp_utc.isoformat()}  temp={latest_m.temperature_c}°C")
        print(f"  raw:    {latest_m.raw_metar}")

    now_local_date = datetime.now(timezone.utc).astimezone(ZoneInfo(st.timezone)).date()
    for metric in ("high", "low"):
        extreme = compute_running_extreme(icao, nws_obs, metric, st.timezone, now_local_date)
        if extreme is None:
            print(f"  running {metric}: no NWS observations in today's local window yet.")
        else:
            print(
                f"  running {metric} (NWS, local date {extreme.local_date}): "
                f"{extreme.value_c:.2f}°C ({c_to_f(extreme.value_c):.1f}°F) "
                f"at {extreme.at_utc.isoformat()}, n_obs={extreme.n_observations}, as_of={extreme.as_of_utc.isoformat()}"
            )

    # --- Ensemble ---
    fetch = await ens.fetch(icao, st.lat, st.lon, forecast_days=3)
    batch_id = str(uuid.uuid4())
    insert_ensemble_members(conn, icao, batch_id, fetch.fetched_at_utc, fetch.members)
    print(f"\nEnsemble forecast: fetched_at={fetch.fetched_at_utc.isoformat()}, {len(fetch.members)} (member,hour) rows.")

    fps = fingerprint_models(fetch)
    for model in sorted(fps):
        fp = fps[model]
        prev = get_last_model_fingerprint(conn, icao, model)
        status = "NEW_RUN" if prev != fp.fingerprint else "same_run"
        if prev != fp.fingerprint:
            insert_model_run_event(conn, icao, model, fp.fingerprint, prev, fp.n_members_hours, fp.detected_at_utc)
        n_members = len({m.member for m in fetch.members if m.model == model})
        print(f"  model={model:<28} members={n_members:<3} fingerprint={fp.fingerprint[:12]} [{status}]")

    print("\n  Per-member daily-extreme quantiles (today, local date {}):".format(now_local_date))
    for metric in ("high", "low"):
        by_model: dict[str, list[float]] = {}
        for me in compute_member_daily_extremes(fetch, metric, st.timezone, now_local_date):
            by_model.setdefault(me.model, []).append(me.value_c)
        for model in sorted(by_model):
            vals = by_model[model]
            q = quantiles_c(vals)
            q_f = {k: round(c_to_f(v), 1) for k, v in q.items()}
            print(f"    {metric:<4} {model:<28} n={len(vals):<3} quantiles(°F)={q_f}")


async def main_async() -> None:
    conn = connect()
    nws = NWSClient()
    metar = MetarClient()
    ens = EnsembleClient()
    try:
        for icao in STATION_ICAOS:
            await run_station(nws, metar, ens, conn, icao)
    finally:
        await nws.aclose()
        await metar.aclose()
        await ens.aclose()
        conn.close()


def main() -> int:
    asyncio.run(main_async())
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Event-driven loop: not a fixed interval, three independently-cadenced
subsystems tied together each cycle (see monitoring/schedule.py):
  - observations: 60s while a station's intraday window (10:00-20:00 local)
    is active, else 600s
  - model runs: checked every 60s, with immediate S2 evaluation on the same
    cycle a new run is detected -- keeps end-to-end reaction well under the
    brief's 2-minute budget
  - order books: refreshed for every market before its S1/S3 decision this
    cycle, and every 300s for markets with an open paper position

Every (market, mechanism) evaluation writes an immutable decision_snapshots
row BEFORE the market can possibly resolve, so forward validation
(monitoring/validation.py) can never look ahead by construction.

PAPER ONLY.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import httpx

from database.db import (
    connect,
    get_last_model_fingerprint,
    get_pending_model_run_reactions,
    get_previous_ensemble_fetch,
    get_settled_order_ids,
    get_settlement_history,
    get_trackable_paper_orders,
    has_existing_order,
    insert_decision_snapshot,
    insert_ensemble_members,
    insert_loop_cycle,
    insert_market_snapshot,
    insert_metar_observations,
    insert_model_run_event,
    insert_model_run_reaction,
    insert_nws_observations,
    insert_settlement,
    mark_model_run_reacted,
    upsert_paper_order,
)
from market.clob import ClobClient, OrderBook
from market.discovery import discover
from market.gamma import GammaClient
from market.resolution import extract_resolved_market
from market.rules import MarketRules
from model.bucket_probability import estimate_bucket_probability
from monitoring.schedule import (
    MODEL_RUN_CHECK_INTERVAL_S,
    OPEN_POSITION_BOOK_REFRESH_S,
    DueTracker,
    observation_interval_s,
)
from paper.exchange import (
    PaperOrder,
    new_limit_order,
    new_market_order,
    poll_limit_order,
    poll_market_order,
    settle,
)
from paper.fees import fetch_fee_bps
from risk.risk_manager import RiskManager
from signals.s1_lockin import generate_s1_signal
from signals.s2_modelrun import generate_s2_signal
from signals.s3_tail import generate_s3_signal
from strategy.decision import decide_order
from utils.stations import STATIONS
from weather.current_extreme import compute_running_extreme
from weather.ensemble import EnsembleClient
from weather.metar import MetarClient
from weather.model_runs import fingerprint_models
from weather.nws import NWSClient

_PRICE_REACTION_EPSILON = 0.005


@dataclass
class CycleReport:
    cycle_no: int
    started_at_utc: datetime
    finished_at_utc: datetime
    stations_observed: list[str] = field(default_factory=list)
    new_runs_detected: list[tuple[str, str]] = field(default_factory=list)  # (station, model)
    s2_signals_fired: int = 0
    s1_signals_fired: int = 0
    s3_signals_fired: int = 0
    orders_placed: int = 0
    orders_filled_this_cycle: int = 0
    orders_expired_this_cycle: int = 0
    settlements_this_cycle: int = 0
    markets_evaluated: int = 0


class EventLoop:
    def __init__(self, max_markets: Optional[int] = None):
        self.max_markets = max_markets
        self.conn = connect()
        self.gamma = GammaClient()
        self.clob = ClobClient()
        self.nws = NWSClient()
        self.metar = MetarClient()
        self.ens = EnsembleClient()
        self.risk = RiskManager()
        self.due = DueTracker()
        self.last_seen_books: dict[str, OrderBook] = {}
        self.station_obs: dict[str, list] = {}
        self.station_ensemble: dict[str, object] = {}
        self.open_orders: dict[str, PaperOrder] = {}
        self.fee_bps_cache: dict[str, tuple[int, int]] = {}  # condition_id -> (maker,taker)
        self.cycle_no = 0
        self._load_state_from_db()

    def _load_state_from_db(self) -> None:
        """Restores cross-restart state: each hourly `app.loop` invocation is
        a fresh process, so without this, every order and every bit of risk
        state placed/updated in a prior run would be invisible here -- no
        further fill polling, no settlement checking, and bankroll/exposure/
        kill-switch silently reset to defaults every hour."""
        for row in get_trackable_paper_orders(self.conn):
            order = PaperOrder.model_validate(row)
            self.open_orders[order.order_id] = order
        open_exposure_usdc = sum(
            o.filled_size * (o.avg_fill_price or 0.0) for o in self.open_orders.values() if o.filled_size > 0
        )
        self.risk.replay_settlement_history(get_settlement_history(self.conn), open_exposure_usdc)

    async def aclose(self) -> None:
        await self.gamma.aclose()
        await self.clob.aclose()
        await self.nws.aclose()
        await self.metar.aclose()
        await self.ens.aclose()
        self.conn.close()

    async def _get_book(self, token_id: str) -> OrderBook:
        book = await self.clob.get_book(token_id)
        self.last_seen_books[token_id] = book
        return book

    async def _get_fee_bps(self, condition_id: str) -> tuple[int, int]:
        if condition_id not in self.fee_bps_cache:
            self.fee_bps_cache[condition_id] = await fetch_fee_bps(self.clob, condition_id)
        return self.fee_bps_cache[condition_id]

    async def run_cycle(self) -> CycleReport:
        self.cycle_no += 1
        started = datetime.now(timezone.utc)
        report = CycleReport(cycle_no=self.cycle_no, started_at_utc=started, finished_at_utc=started)

        markets = await discover()
        # Every discovered market (not just the tradeable subset this cycle
        # evaluates) is persisted here -- monitoring/validation.py joins
        # decision_snapshots against market_snapshots.token_ids_json to
        # recover which token is YES, and needs that row to exist once a
        # market eventually resolves, however far in the future that is.
        for m in markets:
            insert_market_snapshot(self.conn, m)
        tradeable = [m for m in markets if not m["unparseable"] and m["within_horizon"] and len(m["token_ids"]) >= 2]
        if self.max_markets is not None:
            tradeable = tradeable[: self.max_markets]

        stations_needed = {m["rules"]["station"] for m in tradeable}
        now = datetime.now(timezone.utc)

        # --- Observations: cadence-gated per station ---
        for icao in stations_needed:
            interval = observation_interval_s(STATIONS[icao].timezone, now)
            if self.due.is_due(f"obs:{icao}", interval, now):
                obs = await self.nws.get_observations(icao, limit=100)
                insert_nws_observations(self.conn, icao, obs)
                metar_obs = await self.metar.get_recent(icao, hours=6)
                insert_metar_observations(self.conn, icao, metar_obs)
                self.station_obs[icao] = obs
                self.due.mark_ran(f"obs:{icao}", now)
                report.stations_observed.append(icao)

        # --- Model runs: checked on its own cadence; immediate S2 reaction on detection ---
        for icao in stations_needed:
            if not self.due.is_due(f"modelrun:{icao}", MODEL_RUN_CHECK_INTERVAL_S, now):
                continue
            st = STATIONS[icao]
            new_fetch = await self.ens.fetch(icao, st.lat, st.lon, forecast_days=3)
            batch_id = str(uuid.uuid4())
            prev_fetch = get_previous_ensemble_fetch(self.conn, icao, exclude_batch_id=batch_id)
            insert_ensemble_members(self.conn, icao, batch_id, new_fetch.fetched_at_utc, new_fetch.members)
            self.station_ensemble[icao] = new_fetch
            self.due.mark_ran(f"modelrun:{icao}", now)

            fps = fingerprint_models(new_fetch)
            for model, fp in fps.items():
                prev_fp = get_last_model_fingerprint(self.conn, icao, model)
                if prev_fp is None or prev_fp == fp.fingerprint:
                    insert_model_run_event(self.conn, icao, model, fp.fingerprint, prev_fp, fp.n_members_hours, fp.detected_at_utc)
                    continue
                insert_model_run_event(self.conn, icao, model, fp.fingerprint, prev_fp, fp.n_members_hours, fp.detected_at_utc)
                if prev_fetch is None:
                    continue
                report.new_runs_detected.append((icao, model))
                await self._react_to_new_run(icao, model, prev_fetch, new_fetch, tradeable, now, report)

        # --- S1 / S3: every tradeable market, book refreshed before each decision ---
        for m in tradeable:
            report.markets_evaluated += 1
            rules = MarketRules.model_validate(m["rules"])
            icao = rules.station
            obs = self.station_obs.get(icao, [])
            ensemble_fetch = self.station_ensemble.get(icao)
            running = compute_running_extreme(
                icao, obs, rules.metric, rules.timezone, rules.measurement_date,
                rules.window_local_start, rules.window_local_end, as_of_utc=now,
            ) if obs else None

            yes_book = await self._get_book(str(m["token_ids"][0]))
            no_book = await self._get_book(str(m["token_ids"][1]))

            s1_signal, est1 = generate_s1_signal(
                m["market_id"], m["condition_id"], m["question"], rules, running, ensemble_fetch,
                yes_book, no_book, as_of_utc=now,
            )
            await self._record_and_execute("S1_LOCKIN", m, rules, running, ensemble_fetch, yes_book, no_book, s1_signal, est1, now, report)
            if s1_signal:
                report.s1_signals_fired += 1

            s3_signal, est3 = generate_s3_signal(
                m["market_id"], m["condition_id"], m["question"], rules, running, ensemble_fetch,
                yes_book, no_book, m.get("liquidity"), as_of_utc=now,
            )
            await self._record_and_execute("S3_TAIL", m, rules, running, ensemble_fetch, yes_book, no_book, s3_signal, est3, now, report)
            if s3_signal:
                report.s3_signals_fired += 1

        # --- Open positions: poll fills (book refresh cadence-gated at 5 min) ---
        await self._poll_open_orders(now, report)

        # --- Reaction-lag tracking for pending model-run detections ---
        await self._check_pending_reactions(now)

        # --- Settlement: check resolution for markets with open/filled orders ---
        await self._settle_resolved(report)

        report.finished_at_utc = datetime.now(timezone.utc)
        insert_loop_cycle(
            self.conn,
            {
                "cycle_no": report.cycle_no,
                "started_at_utc": report.started_at_utc.isoformat(),
                "finished_at_utc": report.finished_at_utc.isoformat(),
                "markets_evaluated": report.markets_evaluated,
                "s1_signals": report.s1_signals_fired,
                "s2_signals": report.s2_signals_fired,
                "s3_signals": report.s3_signals_fired,
                "orders_placed": report.orders_placed,
                "orders_filled": report.orders_filled_this_cycle,
                "orders_expired": report.orders_expired_this_cycle,
                "settlements": report.settlements_this_cycle,
                "bankroll": self.risk.current_bankroll,
                "open_exposure": self.risk.open_exposure_usdc,
                "realized_pnl_today": self.risk.realized_pnl_today,
                "kill_switch": self.risk.kill_switch_triggered,
            },
        )
        return report

    async def _react_to_new_run(self, icao, model, prev_fetch, new_fetch, tradeable, now, report) -> None:
        for m in tradeable:
            if m["rules"]["station"] != icao:
                continue
            rules = MarketRules.model_validate(m["rules"])
            obs = self.station_obs.get(icao, [])
            running = compute_running_extreme(
                icao, obs, rules.metric, rules.timezone, rules.measurement_date,
                rules.window_local_start, rules.window_local_end, as_of_utc=now,
            ) if obs else None
            yes_book = await self._get_book(str(m["token_ids"][0]))
            no_book = await self._get_book(str(m["token_ids"][1]))
            price_now = yes_book.best_ask
            if price_now is None:
                continue
            reaction_id = insert_model_run_reaction(self.conn, icao, model, m["market_id"], now, price_now)

            signal = generate_s2_signal(
                m["market_id"], m["condition_id"], m["question"], rules, running,
                prev_fetch, new_fetch, price_before=price_now, price_before_at_utc=now,
                yes_book=yes_book, no_book=no_book, as_of_utc=now,
            )
            est = estimate_bucket_probability(rules, running, new_fetch, now)
            await self._record_and_execute("S2_MODELRUN", m, rules, running, new_fetch, yes_book, no_book, signal, est, now, report)
            if signal:
                report.s2_signals_fired += 1
            _ = reaction_id  # kept pending; resolved later in _check_pending_reactions

    async def _record_and_execute(self, mechanism, m, rules, running, ensemble_fetch, yes_book, no_book, signal, est, now, report) -> None:
        order_id = None
        decision = "NO_SIGNAL"
        if signal:
            if has_existing_order(self.conn, m["market_id"], mechanism):
                decision = "SIGNAL_ALREADY_HAS_ORDER"
            else:
                order_decision = decide_order(signal, self.risk, now)
                if order_decision.blocked:
                    decision = f"BLOCKED_BY_RISK: {order_decision.reason}"
                else:
                    order_id = await self._place_order(mechanism, m, signal, order_decision, now)
                    if order_id is None:
                        decision = "PLACEMENT_FAILED_FEE_LOOKUP"
                    else:
                        decision = "SIGNAL_PLACED"
                        report.orders_placed += 1

        insert_decision_snapshot(
            self.conn,
            {
                "market_id": m["market_id"],
                "condition_id": m["condition_id"],
                "mechanism": mechanism,
                "station": rules.station,
                "question": m["question"],
                "measurement_date": rules.measurement_date.isoformat(),
                "bucket": rules.bucket.model_dump(mode="json"),
                "unit": rules.unit,
                "rounding": rules.rounding,
                "metric": rules.metric,
                "running_extreme": running.model_dump(mode="json") if running else None,
                "ensemble_fetched_at_utc": ensemble_fetch.fetched_at_utc.isoformat() if ensemble_fetch else None,
                "n_models_used": est.n_models_used,
                "order_book_yes": {"best_bid": yes_book.best_bid, "best_ask": yes_book.best_ask},
                "order_book_no": {"best_bid": no_book.best_bid, "best_ask": no_book.best_ask},
                "p_model": est.p_model,
                "locked": est.locked,
                "price": signal.price if signal else None,
                "edge_gross": signal.edge_gross if signal else None,
                "cost": signal.cost if signal else None,
                "edge_net": signal.edge_net if signal else None,
                "confidence": signal.confidence if signal else None,
                "action": signal.action if signal else None,
                "decision": decision,
                "reason": signal.reason if signal else est.reason,
                "order_id": order_id,
            },
        )

    async def _place_order(self, mechanism, m, signal, order_decision, now) -> Optional[str]:
        rules_station = m["rules"]["station"]
        token_id = str(m["token_ids"][0] if signal.action == "BUY_YES" else m["token_ids"][1])
        book = self.last_seen_books.get(token_id)
        end_dt = datetime.fromisoformat(m["end_date_utc"]) if m.get("end_date_utc") else now
        try:
            maker_bps, taker_bps = await self._get_fee_bps(m["condition_id"])
        except httpx.HTTPError:
            # Gamma still lists this market as tradeable but its CLOB listing
            # is gone (observed as a 404 on /markets/{condition_id}) -- skip
            # this one signal rather than aborting the whole cycle burst.
            return None

        if order_decision.order_type == "MARKET":
            price_ref = book.best_ask if book else signal.price
            size = order_decision.size_usdc / price_ref if price_ref else 0.0
            order = new_market_order(m["market_id"], m["condition_id"], token_id, mechanism, size, end_dt, taker_bps, placed_at_utc=now)
            order = poll_market_order(order, book) if book else order
        else:
            limit_price = book.best_bid if (book and book.best_bid) else signal.price
            size = order_decision.size_usdc / limit_price if limit_price else 0.0
            order = new_limit_order(m["market_id"], m["condition_id"], token_id, mechanism, limit_price, size, end_dt, maker_bps, placed_at_utc=now)

        if order.filled_size > 0:
            self.risk.record_fill(order.filled_size * (order.avg_fill_price or 0.0))
        self.open_orders[order.order_id] = order
        upsert_paper_order(self.conn, order)
        _ = rules_station
        return order.order_id

    async def _poll_open_orders(self, now, report) -> None:
        refresh_due = self.due.is_due("open_positions_book", OPEN_POSITION_BOOK_REFRESH_S, now)
        for order_id, order in list(self.open_orders.items()):
            if order.status in ("FILLED", "EXPIRED", "CANCELLED"):
                continue
            if order.order_type == "MARKET":
                continue  # market orders resolve at placement time
            if now >= order.market_end_utc:
                # Past its measurement window with no book fetch needed --
                # loading years of formerly-orphaned open orders at startup
                # (see _load_state_from_db) means most of these are old
                # markets that have long since resolved or been delisted
                # from the CLOB; expiring them here avoids one HTTP call per
                # stale order every cycle.
                order.status = "EXPIRED"
                self.open_orders[order_id] = order
                upsert_paper_order(self.conn, order)
                report.orders_expired_this_cycle += 1
                continue
            if not refresh_due:
                continue
            book_before = self.last_seen_books.get(order.token_id)
            try:
                book_after = await self._get_book(order.token_id)
            except httpx.HTTPError:
                # Same delisted-market 404 risk as the fee lookup in
                # _place_order -- skip this order this cycle rather than
                # aborting the whole burst; it is retried next cycle.
                continue
            prior_status = order.status
            order = poll_limit_order(order, book_before, book_after, now)
            self.open_orders[order_id] = order
            if order.filled_size > 0 and prior_status == "OPEN":
                self.risk.record_fill(order.filled_size * (order.avg_fill_price or 0.0))
            if order.status == "FILLED":
                report.orders_filled_this_cycle += 1
            elif order.status == "EXPIRED":
                report.orders_expired_this_cycle += 1
            upsert_paper_order(self.conn, order)
        if refresh_due:
            self.due.mark_ran("open_positions_book", now)

    async def _check_pending_reactions(self, now) -> None:
        pending = get_pending_model_run_reactions(self.conn)
        for row in pending:
            market_id = row["market_id"]
            order = next((o for o in self.open_orders.values() if o.market_id == market_id), None)
            token_id = order.token_id if order else None
            if token_id is None:
                continue
            book = self.last_seen_books.get(token_id)
            if book is None or book.best_ask is None:
                continue
            if abs(book.best_ask - row["price_at_detection"]) >= _PRICE_REACTION_EPSILON:
                detected_at = datetime.fromisoformat(row["detected_at_utc"])
                lag = (now - detected_at).total_seconds()
                mark_model_run_reacted(self.conn, row["id"], now, lag)

    async def _settle_resolved(self, report) -> None:
        if not self.open_orders:
            return
        already_settled = get_settled_order_ids(self.conn)
        candidates = {o.condition_id: o for o in self.open_orders.values() if o.order_id not in already_settled}
        if not candidates:
            return
        resolved_events = await self.gamma.discover_resolved_temperature_events(max_pages=3)
        resolved_by_condition: dict[str, str] = {}
        for ev in resolved_events:
            for mk in ev.get("markets", []):
                rm = extract_resolved_market(ev, mk)
                if rm and rm.condition_id:
                    resolved_by_condition[rm.condition_id] = rm.winning_token_id

        for order in list(self.open_orders.values()):
            if order.order_id in already_settled or order.filled_size <= 0:
                continue
            winner = resolved_by_condition.get(order.condition_id)
            if winner is None:
                continue
            settlement = settle(order, winning_token_id=winner)
            insert_settlement(self.conn, settlement, order.order_id)
            self.risk.record_settlement(settlement.cost_usdc, settlement.pnl_usdc, datetime.now(timezone.utc))
            report.settlements_this_cycle += 1

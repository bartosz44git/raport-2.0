"""Position sizing and risk limits. PAPER ONLY — bankroll is a purely
in-memory paper figure, never a real account balance.

Position sizing:
- S2/S3, and S1 when NOT locked: these are all genuine probability
  ESTIMATES (subject to model/estimation error), so they get fractional
  Kelly at 0.25x (`kelly_multiplier`), capped at `max_position_pct`
  (5% / $5) of the starting bankroll. Fractional Kelly is the standard way
  to reduce variance from the estimate being wrong.
- S1 when LOCKED: P_model is not an estimate — it is a deterministic fact
  established by the monotonic running observation (see
  model/bucket_probability.py's LOCKED case). There is no
  model/estimation error left to size down for the way Kelly assumes; the
  only residual risk is execution/counterparty/liquidity risk on an
  already-decided outcome. That is why LOCKED gets a flat, HIGHER cap
  (`max_locked_position_pct`, 10% / $10) instead of a Kelly-scaled one —
  scaling by Kelly here would be sizing down for uncertainty that does not
  exist.

No martingale: `size_position()` is a pure function of
(mechanism, locked, p_model, price, bankroll_start) — it never reads prior
trade outcomes. A loss can only ever shrink the NEXT size indirectly, via
the exposure / daily-loss / kill-switch gates below eating into headroom —
never by increasing it to "chase" a loss.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel

from utils.config import settings


class PositionSizeDecision(BaseModel):
    size_usdc: float
    blocked: bool
    reason: str
    kelly_fraction: Optional[float] = None


class RiskManager:
    def __init__(self, bankroll_start: Optional[float] = None):
        self.bankroll_start = bankroll_start if bankroll_start is not None else settings.bankroll_usdc
        self.current_bankroll = self.bankroll_start
        self.peak_bankroll = self.bankroll_start
        self.open_exposure_usdc = 0.0
        self.realized_pnl_today = 0.0
        self.trading_day: date = datetime.now().date()
        self.kill_switch_triggered = False
        self.kill_switch_reason: Optional[str] = None

    def _roll_day_if_needed(self, now_utc: datetime) -> None:
        if now_utc.date() != self.trading_day:
            self.trading_day = now_utc.date()
            self.realized_pnl_today = 0.0

    def size_position(
        self,
        mechanism: Literal["S1_LOCKIN", "S2_MODELRUN", "S3_TAIL"],
        locked: bool,
        p_model: float,
        price: float,
        as_of_utc: datetime,
    ) -> PositionSizeDecision:
        self._roll_day_if_needed(as_of_utc)

        if self.kill_switch_triggered:
            return PositionSizeDecision(size_usdc=0.0, blocked=True, reason=f"kill-switch: {self.kill_switch_reason}")

        if self.realized_pnl_today <= -settings.max_daily_loss_pct * self.bankroll_start:
            return PositionSizeDecision(
                size_usdc=0.0, blocked=True,
                reason=f"max daily loss ({settings.max_daily_loss_pct:.0%} of bankroll) reached -- halted for today",
            )

        if not (0.0 < price < 1.0):
            return PositionSizeDecision(size_usdc=0.0, blocked=True, reason="invalid price for sizing")

        kelly_fraction: Optional[float] = None
        if mechanism == "S1_LOCKIN" and locked:
            raw_fraction = settings.max_locked_position_pct
        else:
            edge_fraction = (p_model - price) / (1 - price) if p_model > price else 0.0
            kelly_fraction = max(0.0, edge_fraction) * settings.kelly_multiplier
            raw_fraction = min(kelly_fraction, settings.max_position_pct)

        raw_size = raw_fraction * self.bankroll_start
        remaining_exposure_room = settings.max_exposure_pct * self.bankroll_start - self.open_exposure_usdc
        if remaining_exposure_room <= 0:
            return PositionSizeDecision(
                size_usdc=0.0, blocked=True,
                reason=f"max exposure ({settings.max_exposure_pct:.0%} of bankroll) already reached",
                kelly_fraction=kelly_fraction,
            )

        size = min(raw_size, remaining_exposure_room)
        if size <= 0:
            return PositionSizeDecision(size_usdc=0.0, blocked=True, reason="no edge -- computed size is zero", kelly_fraction=kelly_fraction)

        return PositionSizeDecision(size_usdc=size, blocked=False, reason="ok", kelly_fraction=kelly_fraction)

    def record_fill(self, cost_usdc: float) -> None:
        self.open_exposure_usdc += cost_usdc

    def replay_settlement_history(self, settlements: list[dict], open_exposure_usdc: float) -> None:
        """Restores bankroll/peak-drawdown/kill-switch state after a process
        restart by replaying past settlements in chronological order, then
        applies the current cost of filled-but-unsettled positions as
        exposure. Runs once at startup, before any live trading -- it does
        not violate size_position()'s "no martingale" contract, since no
        sizing decision is made during the replay."""
        for s in settlements:
            self.record_settlement(s["cost_usdc"], s["pnl_usdc"], datetime.fromisoformat(s["settled_at_utc"]))
        self.open_exposure_usdc = open_exposure_usdc

    def record_settlement(self, cost_usdc: float, pnl_usdc: float, as_of_utc: datetime) -> None:
        self._roll_day_if_needed(as_of_utc)
        self.open_exposure_usdc = max(0.0, self.open_exposure_usdc - cost_usdc)
        self.realized_pnl_today += pnl_usdc
        self.current_bankroll += pnl_usdc
        self.peak_bankroll = max(self.peak_bankroll, self.current_bankroll)
        if self.peak_bankroll > 0:
            drawdown = (self.peak_bankroll - self.current_bankroll) / self.peak_bankroll
            if drawdown >= settings.kill_switch_drawdown_pct and not self.kill_switch_triggered:
                self.kill_switch_triggered = True
                self.kill_switch_reason = (
                    f"{drawdown:.1%} drawdown from peak bankroll ${self.peak_bankroll:.2f} "
                    f"(>= {settings.kill_switch_drawdown_pct:.0%} threshold)"
                )

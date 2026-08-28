"""P(final day extreme falls in a market's bucket), combining the already-
observed running extreme with the ensemble forecast for the remainder of the
station-local day. This is the shared core of the S1 LOCK-IN and S3 TAIL
signals (src/signals/s1_lockin.py, s3_tail.py).

Design notes:

- LOCKED: if the metric (high/low) is monotonic across the rest of the day
  (a running max only rises, a running min only falls) and the currently
  observed value already decides a threshold_above/threshold_below bucket in
  the metric's active direction, the outcome cannot change — p_model is
  exactly 1.0 or 0.0, with no forecast needed. A `range`/`exact` bucket that
  currently contains the observation is NOT locked this way, because the
  metric can still move on to leave that bucket later in the day.

- Not locked: p_model is a multi-model blend. Per ensemble member, the
  "final" day extreme is estimated as max(observed_so_far, that member's own
  forecast extreme for the remaining hours of the local day) for a high
  metric (min(...) for low) — a member's raw forecast can never imply a day
  extreme milder than what has already been observed. p_model per model is
  the fraction of that model's members whose final estimate falls in the
  bucket; the reported p_model is the equal-weight average across the models
  that had data for the remaining day. Diurnal decay after the local
  afternoon peak is not hand-modeled with an invented climatological curve —
  it falls out of the ensemble members' own hourly physical simulation,
  which is the more defensible signal given we have no per-station
  historical calibration data.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from market.rounding import apply_rounding, c_to_unit
from market.rules import MarketRules
from weather.current_extreme import RunningExtreme
from weather.ensemble import EnsembleFetch


class BucketProbabilityEstimate(BaseModel):
    p_model: float
    locked: bool
    locked_direction: Optional[Literal["yes", "no"]] = None
    n_models_used: int
    per_model_p: dict[str, float]
    reason: str


def _still_locks_forever(bucket_kind: str, metric: Literal["high", "low"]) -> bool:
    """Whether satisfying this bucket kind, given the metric's monotonic
    direction for the rest of the day, can never be undone."""
    return (metric == "high" and bucket_kind == "threshold_above") or (
        metric == "low" and bucket_kind == "threshold_below"
    )


def _still_reachable(rules: MarketRules, running_value: float) -> bool:
    """Whether the bucket can still possibly be satisfied later, given the
    monotonic running extreme observed so far."""
    b = rules.bucket
    if rules.metric == "high":
        if b.kind in ("threshold_below", "range", "exact"):
            return running_value <= b.upper if b.upper_inclusive else running_value < b.upper
        return True  # threshold_above can't become unreachable as the max rises
    else:
        if b.kind in ("threshold_above", "range", "exact"):
            return running_value >= b.lower if b.lower_inclusive else running_value > b.lower
        return True  # threshold_below can't become unreachable as the min falls


def estimate_bucket_probability(
    rules: MarketRules,
    running_extreme: Optional[RunningExtreme],
    ensemble_fetch: Optional[EnsembleFetch],
    as_of_utc: datetime,
) -> BucketProbabilityEstimate:
    tz = ZoneInfo(rules.timezone)

    observed_so_far_c: Optional[float] = None
    if running_extreme is not None:
        observed_so_far_c = running_extreme.value_c
        rounded_running = apply_rounding(c_to_unit(observed_so_far_c, rules.unit), rules.rounding)

        if rules.bucket.contains(rounded_running) and _still_locks_forever(rules.bucket.kind, rules.metric):
            return BucketProbabilityEstimate(
                p_model=1.0,
                locked=True,
                locked_direction="yes",
                n_models_used=0,
                per_model_p={},
                reason=(
                    f"LOCKED YES: running {rules.metric}={rounded_running}{rules.unit} already satisfies "
                    f"the {rules.bucket.kind} bucket, and the metric is monotonic for the rest of the day "
                    f"so this cannot be undone."
                ),
            )
        if not _still_reachable(rules, rounded_running):
            return BucketProbabilityEstimate(
                p_model=0.0,
                locked=True,
                locked_direction="no",
                n_models_used=0,
                per_model_p={},
                reason=(
                    f"LOCKED NO: running {rules.metric}={rounded_running}{rules.unit} has already moved past "
                    f"what the bucket allows, and the metric is monotonic for the rest of the day so this "
                    f"cannot be undone."
                ),
            )

    if ensemble_fetch is None:
        return BucketProbabilityEstimate(
            p_model=0.5,
            locked=False,
            n_models_used=0,
            per_model_p={},
            reason="No ensemble data available — cannot estimate a probability (returning uninformative 0.5).",
        )

    local_date = as_of_utc.astimezone(tz).date()
    by_model_member: dict[str, dict[str, list[float]]] = {}
    for m in ensemble_fetch.members:
        if m.valid_time_utc.astimezone(tz).date() != local_date or m.valid_time_utc < as_of_utc:
            continue
        by_model_member.setdefault(m.model, {}).setdefault(m.member, []).append(m.temperature_c)

    per_model_p: dict[str, float] = {}
    for model, members in by_model_member.items():
        hits = total = 0
        for vals in members.values():
            remaining_extreme_c = max(vals) if rules.metric == "high" else min(vals)
            if observed_so_far_c is not None:
                combined_c = (
                    max(observed_so_far_c, remaining_extreme_c)
                    if rules.metric == "high"
                    else min(observed_so_far_c, remaining_extreme_c)
                )
            else:
                combined_c = remaining_extreme_c
            combined_value = apply_rounding(c_to_unit(combined_c, rules.unit), rules.rounding)
            total += 1
            if rules.bucket.contains(combined_value):
                hits += 1
        if total:
            per_model_p[model] = hits / total

    if not per_model_p:
        return BucketProbabilityEstimate(
            p_model=0.5,
            locked=False,
            n_models_used=0,
            per_model_p={},
            reason="Ensemble data present but none covers the remaining local day — cannot estimate (0.5).",
        )

    p_model = sum(per_model_p.values()) / len(per_model_p)
    rounded_p = {k: round(v, 3) for k, v in per_model_p.items()}
    return BucketProbabilityEstimate(
        p_model=p_model,
        locked=False,
        n_models_used=len(per_model_p),
        per_model_p=per_model_p,
        reason=(
            f"Not locked. Blended {len(per_model_p)}/4 models (equal-weight); each member's final value is "
            f"max/min(observed_so_far, that member's remaining-day forecast). per_model_p={rounded_p}."
        ),
    )

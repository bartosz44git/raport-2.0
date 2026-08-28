"""Conversion + rounding from full-precision °C to a market's resolution
unit/precision.

Applied ONLY at signal-generation or settlement time — raw observations are
always stored in °C at full precision (src/weather/*), never pre-rounded.
"""
from __future__ import annotations

import math
from typing import Literal


def c_to_f(value_c: float) -> float:
    return value_c * 9 / 5 + 32


def c_to_unit(value_c: float, unit: Literal["F", "C"]) -> float:
    return c_to_f(value_c) if unit == "F" else value_c


def round_half_up(value: float, ndigits: int = 0) -> float:
    """Round-half-away-from-zero, matching the typical meteorological/NWS
    rounding convention — unlike Python's built-in round(), which is
    round-half-to-even and can disagree with it exactly at .5 boundaries."""
    factor = 10**ndigits
    shifted = value * factor
    rounded = math.floor(shifted + 0.5) if shifted >= 0 else math.ceil(shifted - 0.5)
    return rounded / factor


def apply_rounding(value: float, rounding: Literal["as_reported", "nearest_integer"]) -> float:
    if rounding == "nearest_integer":
        return round_half_up(value)
    return value

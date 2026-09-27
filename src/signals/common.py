"""Shared signal type emitted by S1/S2/S3 (src/signals/s1_lockin.py,
s2_modelrun.py, s3_tail.py). PAPER ONLY: a Signal is a research artifact
describing a hypothetical trade for src/paper (Phase 4) to simulate — it is
never executed against any real exchange."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel


class Signal(BaseModel):
    mechanism: Literal["S1_LOCKIN", "S2_MODELRUN", "S3_TAIL"]
    market_id: str
    condition_id: Optional[str]
    question: str
    action: Literal["BUY_YES", "BUY_NO"]
    p_model: float
    price: float
    edge_gross: float
    cost: float
    edge_net: float
    confidence: float
    reason: str
    generated_at_utc: datetime
    extra: dict[str, Any] = {}

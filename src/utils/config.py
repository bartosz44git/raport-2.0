"""Application settings. PAPER ONLY — there is deliberately no field for any
exchange credential/private key and none may ever be added."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    gamma_base_url: str = "https://gamma-api.polymarket.com"
    clob_base_url: str = "https://clob.polymarket.com"
    db_path: str = "paper_trading.sqlite3"
    http_timeout_s: float = 20.0
    # Markets must resolve within this horizon to be tradeable (paper).
    max_days_to_resolution: int = 3

    # --- Signal generation (Phase 3) ---
    # Minimum net edge (after the spread-crossing cost proxy) required to
    # emit a signal, in probability/price units (e.g. 0.03 = 3 cents).
    signal_min_net_edge: float = 0.03
    # S2: minimum |delta P_model| between two ensemble fetches to count as a
    # materially significant distribution shift.
    s2_min_delta: float = 0.05
    # S2: price is considered "moved" once it differs from the pre-run price
    # by more than this (else we assume the market hasn't reacted yet).
    s2_price_moved_threshold: float = 0.01
    # S3: minimum Gamma-reported liquidity (USD) for a tail signal to fire.
    s3_min_liquidity_usd: float = 500.0


settings = Settings()

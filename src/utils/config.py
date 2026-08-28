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


settings = Settings()

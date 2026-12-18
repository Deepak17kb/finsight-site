"""Database engine helpers."""

from __future__ import annotations

import os
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL

from finsight.config import get_settings

QUANT_LOGIN = "finsight_quant_login"      # migration 012: may read schema quant only


@lru_cache(maxsize=4)
def get_engine(dbname: str | None = None) -> Engine:
    return create_engine(get_settings().database_url(dbname), pool_pre_ping=True, future=True)


@lru_cache(maxsize=4)
def get_quant_engine(dbname: str | None = None) -> Engine | None:
    """The Quant Agent's own connection (role finsight_quant_login), or None if .env has no QUANT_DB_PASSWORD
    (run scripts/setup_quant_login.py). Callers then fall back to the app connection, where generated SQL still
    runs under SET LOCAL ROLE finsight_quant in a read-only transaction."""
    s = get_settings()
    pw = os.getenv("QUANT_DB_PASSWORD")
    if not pw:
        return None
    url = URL.create("postgresql+psycopg", username=QUANT_LOGIN, password=pw, host=s.postgres_host,
                     port=s.postgres_port, database=dbname or s.postgres_db)
    return create_engine(url, pool_pre_ping=True, future=True, pool_size=2, max_overflow=0)

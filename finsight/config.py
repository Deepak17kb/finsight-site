"""Settings (from .env) and the company universe (from config/companies.yaml)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, field_validator, model_validator

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
# The hosted public demo (deploy/hf_space): figures, prices and governance only; no documents are shipped, so every
# company has doc_coverage = false there and the coverage notes say why.
DEMO = os.getenv("FINSIGHT_DEMO") == "1"
DEMO_NOTE = "document search runs only in the full system"
CACHE_DIR = DATA_DIR / "cache"
MIGRATIONS_DIR = ROOT / "sql" / "migrations"

Segment = Literal["IT Services", "AI & Engineering", "Fintech"]


class Settings(BaseModel):
    postgres_user: str
    postgres_password: str
    postgres_db: str
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "qwen3:4b"

    def database_url(self, dbname: str | None = None) -> str:
        db = dbname or self.postgres_db
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{db}"
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    missing = [k for k in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB") if not os.getenv(k)]
    if missing:
        raise RuntimeError(f"Missing in .env: {', '.join(missing)} (copy .env.example to .env)")
    return Settings(
        postgres_user=os.environ["POSTGRES_USER"],
        postgres_password=os.environ["POSTGRES_PASSWORD"],
        postgres_db=os.environ["POSTGRES_DB"],
        postgres_host=os.getenv("POSTGRES_HOST", "localhost"),
        postgres_port=int(os.getenv("POSTGRES_PORT", "5432")),
        ollama_host=os.getenv("OLLAMA_HOST", "http://localhost:11434"),
        ollama_model=os.getenv("OLLAMA_MODEL", "qwen3:4b"),
    )


class Company(BaseModel):
    symbol: str
    name: str
    segment: Segment
    yf_ticker: str
    doc_coverage: bool = False
    confirmed: bool = False

    @field_validator("symbol")
    @classmethod
    def _upper(cls, v: str) -> str:
        if v != v.upper() or not v.isalnum():
            raise ValueError(f"symbol must be upper-case alphanumeric NSE symbol, got {v!r}")
        return v


class MarketIndex(BaseModel):
    symbol: str
    name: str
    yf_ticker: str


class Universe(BaseModel):
    market_index: MarketIndex
    companies: list[Company]

    @model_validator(mode="after")
    def _unique(self) -> "Universe":
        for field in ("symbol", "yf_ticker"):
            values = [getattr(c, field) for c in self.companies]
            dupes = {v for v in values if values.count(v) > 1}
            if dupes:
                raise ValueError(f"duplicate {field} in companies.yaml: {sorted(dupes)}")
        return self

    def by_symbol(self, symbol: str) -> Company:
        for c in self.companies:
            if c.symbol == symbol:
                return c
        raise KeyError(symbol)


def load_universe(path: Path | None = None) -> Universe:
    path = path or CONFIG_DIR / "companies.yaml"
    with open(path, encoding="utf-8") as f:
        return Universe.model_validate(yaml.safe_load(f))

"""SQLAlchemy Core table handles.

sql/migrations/*.sql is the source of truth for DDL; these definitions only
mirror the columns so Python code can build queries. tests/test_migrations.py
checks they stay in sync with the real database.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    Table,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

companies = Table(
    "companies",
    metadata,
    Column("symbol", Text, primary_key=True),
    Column("name", Text),
    Column("segment", Text),
    Column("yf_ticker", Text),
    Column("doc_coverage", Boolean),
    Column("confirmed", Boolean),
    Column("updated_at", DateTime(timezone=True)),
)

financial_facts = Table(
    "financial_facts",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("symbol", Text),
    Column("metric", Text),
    Column("period_type", Text),
    Column("fiscal_year", Integer),
    Column("fiscal_quarter", Integer),
    Column("consolidated", Boolean),
    Column("value", Numeric),
    Column("unit", Text),
    Column("valid_from", Date),
    Column("valid_to", Date),
    Column("known_at", Date),
    Column("superseded_at", Date),
    Column("source", Text),
    Column("source_ref", Text),
    Column("recorded_at", DateTime(timezone=True)),
)

prices = Table(
    "prices",
    metadata,
    Column("symbol", Text, primary_key=True),
    Column("date", Date, primary_key=True),
    Column("open", Numeric),
    Column("high", Numeric),
    Column("low", Numeric),
    Column("close", Numeric),
    Column("adj_close", Numeric),
    Column("volume", BigInteger),
    Column("source", Text),
    Column("fetched_at", DateTime(timezone=True)),
)

data_quality_flags = Table(
    "data_quality_flags",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("symbol", Text),
    Column("metric", Text),
    Column("period_type", Text),
    Column("fiscal_year", Integer),
    Column("fiscal_quarter", Integer),
    Column("flag_type", Text),
    Column("value_a", Numeric),
    Column("source_a", Text),
    Column("ref_a", Text),
    Column("value_b", Numeric),
    Column("source_b", Text),
    Column("ref_b", Text),
    Column("details", JSONB),
    Column("resolved", Boolean),
    Column("created_at", DateTime(timezone=True)),
)

ingest_runs = Table(
    "ingest_runs",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("loader", Text),
    Column("target", Text),
    Column("content_sha256", Text),
    Column("status", Text),
    Column("rows_written", Integer),
    Column("details", JSONB),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
)

-- 001_core_bitemporal.sql
-- Core Phase 1 schema. Design notes: docs/decisions.md (ADR-001).
--
-- Bitemporal fact model:
--   valid_from / valid_to   VALID TIME: the fiscal period the figure describes
--                           (e.g. FY2026 Q1 = 2025-04-01 .. 2025-06-30).
--   known_at                KNOWLEDGE TIME start: the date the figure became public.
--   superseded_at           KNOWLEDGE TIME end: the date a restatement replaced it
--                           (NULL = still the current version).
--   recorded_at             When FinSight ingested the row (system/audit time).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE companies (
    symbol        TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    segment       TEXT NOT NULL CHECK (segment IN ('IT Services', 'AI & Engineering', 'Fintech')),
    yf_ticker     TEXT NOT NULL UNIQUE,
    doc_coverage  BOOLEAN NOT NULL DEFAULT FALSE,
    confirmed     BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE financial_facts (
    id              BIGSERIAL PRIMARY KEY,
    symbol          TEXT NOT NULL REFERENCES companies(symbol),
    metric          TEXT NOT NULL,                -- canonical name, see finsight/metrics.py
    period_type     TEXT NOT NULL CHECK (period_type IN ('quarter', 'annual')),
    fiscal_year     INTEGER NOT NULL,             -- Indian FY: FY2026 = Apr 2025 .. Mar 2026
    fiscal_quarter  INTEGER CHECK (fiscal_quarter BETWEEN 1 AND 4),
    consolidated    BOOLEAN NOT NULL DEFAULT TRUE,
    value           NUMERIC NOT NULL,
    unit            TEXT NOT NULL DEFAULT 'INR',
    valid_from      DATE NOT NULL,
    valid_to        DATE NOT NULL,
    known_at        DATE NOT NULL,
    superseded_at   DATE,
    source          TEXT NOT NULL CHECK (source IN ('xbrl', 'pdf', 'yfinance')),
    source_ref      TEXT,                         -- file SHA-256 / page / URL
    recorded_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (valid_to >= valid_from),
    CHECK (superseded_at IS NULL OR superseded_at > known_at),
    CHECK ((period_type = 'quarter') = (fiscal_quarter IS NOT NULL))
);

-- At most one CURRENT version per fact key and source.
CREATE UNIQUE INDEX financial_facts_current_uq
    ON financial_facts (symbol, metric, period_type, fiscal_year, COALESCE(fiscal_quarter, 0), consolidated, source)
    WHERE superseded_at IS NULL;

CREATE INDEX financial_facts_knowledge_idx ON financial_facts (known_at, superseded_at);
CREATE INDEX financial_facts_lookup_idx ON financial_facts (symbol, metric, fiscal_year);

-- "As known on date d": every version that was public on d and not yet replaced.
CREATE FUNCTION facts_as_of(d DATE)
RETURNS SETOF financial_facts
LANGUAGE sql STABLE AS $$
    SELECT * FROM financial_facts
    WHERE known_at <= d
      AND (superseded_at IS NULL OR superseded_at > d)
$$;

CREATE TABLE prices (
    symbol      TEXT NOT NULL,                    -- company symbol or index symbol (NIFTY_IT)
    date        DATE NOT NULL,
    open        NUMERIC,
    high        NUMERIC,
    low         NUMERIC,
    close       NUMERIC NOT NULL,
    adj_close   NUMERIC,
    volume      BIGINT,
    source      TEXT NOT NULL DEFAULT 'yfinance',
    fetched_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (symbol, date)
);

CREATE TABLE data_quality_flags (
    id              BIGSERIAL PRIMARY KEY,
    symbol          TEXT REFERENCES companies(symbol),
    metric          TEXT,
    period_type     TEXT,
    fiscal_year     INTEGER,
    fiscal_quarter  INTEGER,
    flag_type       TEXT NOT NULL,                -- e.g. xbrl_pdf_mismatch, conflicting_version
    value_a         NUMERIC,
    source_a        TEXT,
    ref_a           TEXT,
    value_b         NUMERIC,
    source_b        TEXT,
    ref_b           TEXT,
    details         JSONB NOT NULL DEFAULT '{}'::jsonb,
    resolved        BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE ingest_runs (
    id              BIGSERIAL PRIMARY KEY,
    loader          TEXT NOT NULL,
    target          TEXT,
    content_sha256  TEXT,
    status          TEXT NOT NULL CHECK (status IN ('ok', 'skipped_unchanged', 'error')),
    rows_written    INTEGER NOT NULL DEFAULT 0,
    details         JSONB NOT NULL DEFAULT '{}'::jsonb,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ
);
CREATE INDEX ingest_runs_lookup_idx ON ingest_runs (loader, target, started_at DESC);

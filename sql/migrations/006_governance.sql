-- 006_governance.sql
-- Governance data (Phase 1 step 4). Every row carries known_at (when it became
-- public) so governance features are point-in-time like financial facts.
-- Design: docs/decisions.md ADR-007.

-- Quarterly shareholding pattern (NSE shareholding master + SHP XBRL).
CREATE TABLE shareholding (
    symbol                      TEXT NOT NULL REFERENCES companies(symbol),
    period_end                  DATE NOT NULL,          -- quarter the pattern is "as on"
    known_at                    DATE NOT NULL,          -- NSE broadcast date
    record_id                   TEXT NOT NULL,          -- NSE record (a revision gets a new record)
    promoter_pct                NUMERIC,                -- promoter & promoter group, % of total shares
    public_pct                  NUMERIC,
    employee_trust_pct          NUMERIC,
    promoter_pledged            BOOLEAN,                -- SHP declaration: any promoter shares pledged?
    promoter_ndu                BOOLEAN,                -- ... under non-disposal undertaking?
    promoter_other_encumbrance  BOOLEAN,                -- ... encumbered in any other way?
    revised                     BOOLEAN NOT NULL DEFAULT FALSE,
    xbrl_url                    TEXT,
    recorded_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (symbol, period_end, record_id)
);
CREATE INDEX shareholding_known_idx ON shareholding (symbol, known_at);

-- NSE pledge database (SAST) snapshots. The API only serves the latest snapshot,
-- so history accumulates one row per load when the snapshot changes.
CREATE TABLE pledge_snapshots (
    symbol                      TEXT NOT NULL REFERENCES companies(symbol),
    as_of                       DATE NOT NULL,          -- shareholding date the snapshot refers to
    known_at                    DATE NOT NULL,          -- NSE broadcast date of the snapshot
    promoter_holding_pct        NUMERIC,
    promoter_shares             BIGINT,
    shares_pledged              BIGINT,
    pledged_pct_of_total_shares NUMERIC,                -- shares_pledged / total issued shares x 100 (as NSE reports)
    total_issued_shares         BIGINT,
    raw                         JSONB NOT NULL,
    recorded_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (symbol, as_of, known_at)
);

-- Auditor and audit opinion per results filing (from the results XBRL already cached).
CREATE TABLE audit_reports (
    symbol        TEXT NOT NULL REFERENCES companies(symbol),
    period_end    DATE NOT NULL,
    consolidated  BOOLEAN NOT NULL,
    known_at      DATE NOT NULL,
    audited       BOOLEAN,                -- audited (annual) vs limited review (quarters)
    auditor_firm  TEXT,
    auditor_key   TEXT,                   -- normalised firm name, for change detection
    opinion       TEXT CHECK (opinion IN ('unmodified', 'modified')),
    opinion_text  TEXT,
    source_ref    TEXT NOT NULL,
    PRIMARY KEY (symbol, period_end, consolidated, known_at)
);

-- Board / committees / investor complaints (SEBI Integrated Filing - Governance, 2025 onward).
CREATE TABLE board_snapshots (
    symbol                          TEXT NOT NULL REFERENCES companies(symbol),
    quarter_end                     DATE NOT NULL,
    known_at                        DATE NOT NULL,
    filing_kind                     TEXT NOT NULL,     -- 'New' | 'Revision'
    n_directors                     INTEGER,
    n_independent                   INTEGER,
    max_independent_tenure_years    NUMERIC,
    board_composition_compliant     BOOLEAN,
    audit_committee_compliant       BOOLEAN,
    complaints_received             INTEGER,
    complaints_disposed             INTEGER,
    complaints_pending              INTEGER,
    xbrl_url                        TEXT NOT NULL,
    details                         JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (symbol, quarter_end, known_at, filing_kind)
);

-- Discrete governance events (exchange announcements, or derived from the tables above).
CREATE TABLE governance_events (
    id          BIGSERIAL PRIMARY KEY,
    symbol      TEXT NOT NULL REFERENCES companies(symbol),
    event_date  DATE NOT NULL,           -- = known_at
    event_type  TEXT NOT NULL,           -- auditor_resignation | auditor_appointment | auditor_change | auditor_firm_changed | modified_audit_opinion
    scope       TEXT NOT NULL DEFAULT 'company',   -- 'company' | 'subsidiary'
    title       TEXT,
    source      TEXT NOT NULL,           -- 'nse_announcement' | 'derived:audit_reports'
    source_url  TEXT,
    details     JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (symbol, event_type, event_date, source_url)
);
CREATE INDEX governance_events_lookup_idx ON governance_events (symbol, event_type, event_date);

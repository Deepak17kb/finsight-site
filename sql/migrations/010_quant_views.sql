-- 010_quant_views.sql
-- The approved, read-only surface for text-to-SQL (Phase 3 fine-tune, Phase 5 Quant Agent).
-- Generated SQL may read ONLY schema `quant`; it runs as role finsight_quant (NOLOGIN, granted
-- nothing else) inside a READ ONLY transaction with a statement timeout (finsight/quant/sql.py).
-- Views apply the existing reader rules: headline_facts() for figures, prices_clean for prices.

CREATE SCHEMA IF NOT EXISTS quant;

CREATE OR REPLACE VIEW quant.companies AS
    SELECT symbol, name, segment, doc_coverage AS has_documents
    FROM companies;

-- headline_facts() is LANGUAGE sql with the caller's rights, so a view calling it directly would need
-- finsight_quant to read financial_facts. This fixed, argument-free wrapper runs as its owner instead.
CREATE OR REPLACE FUNCTION quant.headline_today()
RETURNS TABLE (symbol TEXT, metric TEXT, period_type TEXT, fiscal_year INTEGER, fiscal_quarter INTEGER,
               value NUMERIC, unit TEXT, valid_to DATE, known_at DATE, source TEXT)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT symbol, metric, period_type, fiscal_year, fiscal_quarter, value, unit, valid_to, known_at, source
    FROM headline_facts(current_date)
$$;
REVOKE ALL ON FUNCTION quant.headline_today() FROM PUBLIC;

-- One headline figure per company, metric and period, as known today.
-- Money in Rs crore; EPS in Rs per share. fiscal_year 2026 = FY2026 = April 2025 - March 2026.
CREATE OR REPLACE VIEW quant.financials AS
    SELECT symbol, metric, period_type, fiscal_year, fiscal_quarter,
           CASE WHEN unit = 'INR' THEN round(value / 1e7, 2) ELSE round(value, 2) END AS value,
           CASE WHEN unit = 'INR' THEN 'INR crore' ELSE 'INR per share' END AS unit,
           valid_to AS period_end, known_at, source
    FROM quant.headline_today();

CREATE OR REPLACE VIEW quant.prices AS
    SELECT symbol, date, open, high, low, close, adj_close, volume
    FROM prices_clean;

CREATE OR REPLACE VIEW quant.shareholding AS
    SELECT DISTINCT ON (symbol, period_end)
           symbol, period_end AS quarter_end, known_at, promoter_pct, public_pct, employee_trust_pct,
           promoter_pledged, promoter_ndu, promoter_other_encumbrance
    FROM shareholding
    ORDER BY symbol, period_end, known_at DESC;

CREATE OR REPLACE VIEW quant.audit_reports AS
    SELECT symbol, period_end, EXTRACT(YEAR FROM period_end)::int + (EXTRACT(MONTH FROM period_end) > 3)::int AS fiscal_year,
           consolidated, known_at, auditor_firm, NULLIF(opinion, '') AS opinion
    FROM audit_reports
    WHERE EXTRACT(MONTH FROM period_end) = 3;          -- annual (March) audit reports only

CREATE OR REPLACE VIEW quant.governance_events AS
    SELECT symbol, event_date, event_type, title
    FROM governance_events;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'finsight_quant') THEN
        CREATE ROLE finsight_quant NOLOGIN;
    END IF;
END $$;

GRANT USAGE ON SCHEMA quant TO finsight_quant;
GRANT SELECT ON ALL TABLES IN SCHEMA quant TO finsight_quant;
GRANT EXECUTE ON FUNCTION quant.headline_today() TO finsight_quant;
-- Views read their tables with the owner's rights, so the role is granted nothing in schema public.
-- The application user must be a member of the role to SET ROLE to it.
DO $$
BEGIN
    EXECUTE format('GRANT finsight_quant TO %I', current_user);
END $$;

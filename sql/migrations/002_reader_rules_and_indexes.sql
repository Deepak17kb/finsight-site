-- 002_reader_rules_and_indexes.sql
-- One source of truth for "which value do readers see": the rules that lived in
-- Python (finsight.facts.facts_frame) move into SQL so the Quant Agent's SQL and
-- the Python readers can never disagree. See docs/decisions.md ADR-006.

-- Lookups used by the reader rules and by data-quality reports.
CREATE INDEX data_quality_flags_key_idx
    ON data_quality_flags (flag_type, symbol, metric, period_type, fiscal_year, COALESCE(fiscal_quarter, 0));
-- Cross-sectional price queries ("all symbols between two dates").
CREATE INDEX prices_date_idx ON prices (date);

-- Latest known version of every fact (all sources, both bases).
CREATE VIEW facts_current AS
    SELECT * FROM financial_facts WHERE superseded_at IS NULL;

-- Reader rules, as known on date d:
--   1. bitemporal as-of (facts_as_of)
--   2. drop XBRL values reviewed as unreliable (flag xbrl_suspect, prefer=exclude):
--      missing is better than wrong; no later value leaks in, so this is safe for
--      point-in-time use
--   3. basis: 'consolidated' | 'standalone' | 'headline' (= consolidated where the
--      company reports it at all on that date, else standalone)
--   4. one value per key: xbrl > pdf > yfinance, except keys flagged
--      xbrl_pdf_mismatch with prefer=pdf (confirmed XBRL filing errors). The PDF
--      value is only visible once it was public (rule 1).
CREATE FUNCTION headline_facts(d DATE, basis TEXT DEFAULT 'headline')
RETURNS TABLE (
    symbol TEXT, metric TEXT, period_type TEXT, fiscal_year INTEGER, fiscal_quarter INTEGER,
    consolidated BOOLEAN, value NUMERIC, unit TEXT, valid_from DATE, valid_to DATE,
    known_at DATE, source TEXT, source_ref TEXT
)
LANGUAGE sql STABLE AS $$
    WITH base AS (
        SELECT f.* FROM facts_as_of(d) f
        WHERE NOT (f.source = 'xbrl' AND EXISTS (
            SELECT 1 FROM data_quality_flags q
            WHERE q.flag_type = 'xbrl_suspect' AND q.details->>'prefer' = 'exclude'
              AND q.symbol = f.symbol AND q.metric = f.metric AND q.period_type = f.period_type
              AND q.fiscal_year = f.fiscal_year
              AND COALESCE(q.fiscal_quarter, 0) = COALESCE(f.fiscal_quarter, 0)))
    ),
    with_basis AS (
        SELECT b.*, bool_or(b.consolidated) OVER (PARTITION BY b.symbol) AS symbol_has_consolidated
        FROM base b
    ),
    chosen_basis AS (
        SELECT * FROM with_basis w
        WHERE CASE basis
                WHEN 'consolidated' THEN w.consolidated
                WHEN 'standalone'   THEN NOT w.consolidated
                ELSE w.consolidated OR NOT w.symbol_has_consolidated
              END
    ),
    ranked AS (
        SELECT c.*,
               CASE
                 WHEN c.source = 'pdf' AND EXISTS (
                     SELECT 1 FROM data_quality_flags q
                     WHERE q.flag_type = 'xbrl_pdf_mismatch' AND q.details->>'prefer' = 'pdf'
                       AND q.symbol = c.symbol AND q.metric = c.metric AND q.period_type = c.period_type
                       AND q.fiscal_year = c.fiscal_year
                       AND COALESCE(q.fiscal_quarter, 0) = COALESCE(c.fiscal_quarter, 0)) THEN -1
                 WHEN c.source = 'xbrl' THEN 0
                 WHEN c.source = 'pdf' THEN 1
                 ELSE 2
               END AS prio
        FROM chosen_basis c
    )
    SELECT DISTINCT ON (r.symbol, r.metric, r.period_type, r.fiscal_year, COALESCE(r.fiscal_quarter, 0), r.consolidated)
           r.symbol, r.metric, r.period_type, r.fiscal_year, r.fiscal_quarter, r.consolidated,
           r.value, r.unit, r.valid_from, r.valid_to, r.known_at, r.source, r.source_ref
    FROM ranked r
    ORDER BY r.symbol, r.metric, r.period_type, r.fiscal_year, COALESCE(r.fiscal_quarter, 0), r.consolidated,
             r.prio, r.known_at DESC
$$;

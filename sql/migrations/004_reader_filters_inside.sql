-- 004_reader_filters_inside.sql
-- headline_facts() gets optional symbol / metric filters applied INSIDE the
-- function. With `SET jit = off` (003) Postgres no longer inlines the function,
-- so outer WHERE clauses were not pushed down and every call computed all facts.
--   * the symbol filter is applied first (it is the window's partition key, so
--     it cannot change any result);
--   * the metric filter is applied AFTER the headline-basis decision, which is
--     made per symbol over all metrics (same semantics as before).

DROP FUNCTION headline_facts(DATE, TEXT);

CREATE FUNCTION headline_facts(
    d DATE,
    basis TEXT DEFAULT 'headline',
    p_symbols TEXT[] DEFAULT NULL,
    p_metrics TEXT[] DEFAULT NULL
)
RETURNS TABLE (
    symbol TEXT, metric TEXT, period_type TEXT, fiscal_year INTEGER, fiscal_quarter INTEGER,
    consolidated BOOLEAN, value NUMERIC, unit TEXT, valid_from DATE, valid_to DATE,
    known_at DATE, source TEXT, source_ref TEXT
)
LANGUAGE sql STABLE
SET jit = off
AS $$
    WITH base AS (
        SELECT f.* FROM financial_facts f
        WHERE f.known_at <= d AND (f.superseded_at IS NULL OR f.superseded_at > d)
          AND (p_symbols IS NULL OR f.symbol = ANY(p_symbols))
          AND NOT (f.source = 'xbrl' AND EXISTS (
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
          AND (p_metrics IS NULL OR w.metric = ANY(p_metrics))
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

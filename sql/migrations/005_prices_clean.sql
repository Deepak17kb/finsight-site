-- 005_prices_clean.sql
-- Prices with rows reviewed as bad data removed (data_quality_flags 'price_anomaly'
-- with details.exclude = true, e.g. a listing day Yahoo did not adjust for a later
-- bonus). Raw rows stay in `prices`; analysis (returns, event studies) reads this view.
CREATE VIEW prices_clean AS
    SELECT p.* FROM prices p
    WHERE NOT EXISTS (
        SELECT 1 FROM data_quality_flags q
        WHERE q.flag_type = 'price_anomaly'
          AND (q.details->>'exclude')::boolean
          AND q.details->>'series' = p.symbol
          AND (q.details->>'date')::date = p.date
    );

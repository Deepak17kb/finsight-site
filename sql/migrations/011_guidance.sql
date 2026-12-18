-- Management guidance, aspirations and reported full-year actuals, extracted from earnings-call transcripts
-- (Phase 4 credibility score; finsight/analysis/credibility.py, scripts/extract_guidance.py).
-- Every row quotes the sentence it came from, with its page; its numbers were checked to appear in that sentence.
CREATE TABLE guidance_items (
    item_id     BIGSERIAL PRIMARY KEY,
    doc_id      BIGINT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    symbol      TEXT NOT NULL REFERENCES companies(symbol),
    kind        TEXT NOT NULL CHECK (kind IN ('guidance', 'actual', 'aspiration')),
    metric      TEXT NOT NULL CHECK (metric IN ('revenue_growth_cc', 'services_revenue_growth_cc',
                                                'operating_margin', 'effective_tax_rate')),
    basis       TEXT NOT NULL CHECK (basis IN ('reported', 'adjusted')),   -- adjusted = excluding one-offs
    target_fy   INT,                -- fiscal year the figure is about; NULL for an aspiration with no period
    low         NUMERIC NOT NULL,   -- percent; an actual has low = high
    high        NUMERIC NOT NULL,
    page        INT  NOT NULL,
    quote       TEXT NOT NULL,      -- verbatim sentence from the transcript page
    known_at    DATE NOT NULL,      -- the transcript's publication date (point-in-time reads)
    extractor   TEXT NOT NULL,      -- provider:model and prompt version
    CHECK (low <= high),
    UNIQUE NULLS NOT DISTINCT (doc_id, kind, metric, basis, target_fy, low, high)
);
CREATE INDEX guidance_items_symbol ON guidance_items (symbol, metric, target_fy);

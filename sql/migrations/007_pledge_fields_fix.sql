-- 007_pledge_fields_fix.sql
-- Correction (2026-11-26): 006 stored NSE's `numSharesPledged` / `percSharesPledged`
-- as if they were promoter pledges. They are shares pledged in the depository system
-- by ANY holder (mostly investors' margin pledges). Promoter encumbrance is in
-- `totPromoterShares` / `percPromoterShares` / `percTotShares`. Columns are renamed
-- to say what they hold, and the promoter columns are backfilled from `raw`.

ALTER TABLE pledge_snapshots RENAME COLUMN shares_pledged TO depository_pledged_shares;
ALTER TABLE pledge_snapshots RENAME COLUMN pledged_pct_of_total_shares TO depository_pledged_pct_of_total;
ALTER TABLE pledge_snapshots
    ADD COLUMN promoter_encumbered_shares         BIGINT,
    ADD COLUMN promoter_encumbered_pct_of_promoter NUMERIC,
    ADD COLUMN promoter_encumbered_pct_of_total    NUMERIC;

UPDATE pledge_snapshots SET
    promoter_encumbered_shares          = NULLIF(trim(raw->>'totPromoterShares'), '')::bigint,
    promoter_encumbered_pct_of_promoter = NULLIF(trim(raw->>'percPromoterShares'), '')::numeric,
    promoter_encumbered_pct_of_total    = NULLIF(trim(raw->>'percTotShares'), '')::numeric;

COMMENT ON COLUMN pledge_snapshots.depository_pledged_shares IS
    'Shares pledged in the depository by ANY holder (incl. margin pledges); NOT a promoter-pledge measure';
COMMENT ON COLUMN pledge_snapshots.promoter_encumbered_shares IS
    'Promoter & promoter-group shares encumbered (pledge etc.), per NSE pledge database';

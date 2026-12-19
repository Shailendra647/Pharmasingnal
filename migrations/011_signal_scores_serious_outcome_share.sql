-- Add precomputed serious-outcome share to signal_scores (Phase: outcomes share).
-- serious_outcome_share = distinct cases with drug+event that have a serious
-- outcome (DE/LT/HO) / a. NULL until populated by the signal engine.
ALTER TABLE signal_scores
    ADD COLUMN IF NOT EXISTS serious_outcome_share DOUBLE PRECISION;

-- No index: the column is read per row already fetched; sort uses COALESCE.

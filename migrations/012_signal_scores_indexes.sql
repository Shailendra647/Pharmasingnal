-- Indexes supporting the /signals list sort + filter paths.
-- The list filters on period='all' and primary_suspect_mode, then sorts by
-- one of: a, drug, event, prr, ror, chi_square, serious_outcome_share.
CREATE INDEX IF NOT EXISTS idx_signal_scores_list_mode
    ON signal_scores (primary_suspect_mode, period, a);

CREATE INDEX IF NOT EXISTS idx_signal_scores_drug
    ON signal_scores (drug);

CREATE INDEX IF NOT EXISTS idx_signal_scores_event
    ON signal_scores (event);

CREATE INDEX IF NOT EXISTS idx_signal_scores_prr
    ON signal_scores (COALESCE(prr, 0));

CREATE INDEX IF NOT EXISTS idx_signal_scores_ror
    ON signal_scores (COALESCE(ror, 0));

CREATE INDEX IF NOT EXISTS idx_signal_scores_chi_square
    ON signal_scores (COALESCE(chi_square, 0));

CREATE INDEX IF NOT EXISTS idx_signal_scores_serious_share
    ON signal_scores (COALESCE(serious_outcome_share, 0));
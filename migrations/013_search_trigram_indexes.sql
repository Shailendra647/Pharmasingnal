-- Trigram indexes for the autocomplete search.
--
-- `/api/search/drugs` and `/api/search/events` match '%term%' against the whole
-- corpus vocabulary (all case drugs / all case reactions) on every keystroke.
-- A btree index cannot serve a leading wildcard, so without these indexes each
-- keystroke is a sequential scan of every report's drug and reaction rows —
-- 1.6 M and 1.3 M rows on one quarter of FAERS alone.
--
-- pg_trgm may not be available on a locked-down server. The migration then
-- creates nothing and the search keeps its statement-timeout backstop
-- (DB_SEARCH_STATEMENT_TIMEOUT_MS) instead of failing the deploy.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm') THEN
        -- EXECUTE runs each utility command as its own statement, which is how
        -- CREATE EXTENSION and CREATE INDEX can share one guarded block.
        EXECUTE 'CREATE EXTENSION IF NOT EXISTS pg_trgm';

        EXECUTE 'CREATE INDEX IF NOT EXISTS idx_case_drugs_drug_trgm '
                'ON case_drugs USING gin (drug_normalized gin_trgm_ops)';
        EXECUTE 'CREATE INDEX IF NOT EXISTS idx_case_events_event_trgm '
                'ON case_events USING gin (event_term gin_trgm_ops)';
        EXECUTE 'CREATE INDEX IF NOT EXISTS idx_signal_scores_drug_trgm '
                'ON signal_scores USING gin (drug gin_trgm_ops)';
        EXECUTE 'CREATE INDEX IF NOT EXISTS idx_signal_scores_event_trgm '
                'ON signal_scores USING gin (event gin_trgm_ops)';
    END IF;
END
$$;

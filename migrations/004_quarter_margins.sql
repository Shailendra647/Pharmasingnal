-- Per-quarter corpus margins, stored at ingest (signal page read path).
--
-- The signal page needs, for each loaded quarter, three counts that do not
-- depend on the pair: how many current cases mention the drug, how many
-- mention the reaction, and how many current cases the quarter holds. Those
-- were counted live on every page view — three grouped scans of case_drugs
-- (15.2 M rows), case_events (11.3 M) and cases (3.2 M) that together cost
-- 4–8 s per page.
--
-- Storing the margins turns that into a handful of primary-key lookups: one
-- row per quarter from quarter_population, one per drug, one per event. The
-- pair-specific co-occurrence count `a` already lives in signal_quarterly.
--
-- Written by app.repositories.signal_repository.refresh_quarter_margins(),
-- which scripts/run_ingestion.py runs after every load/dedup pass, and by
-- scripts/refresh_quarter_margins.py for an existing corpus.
CREATE TABLE IF NOT EXISTS quarter_population (
    quarter         TEXT PRIMARY KEY,
    n               BIGINT NOT NULL CHECK (n >= 0)
);

CREATE TABLE IF NOT EXISTS drug_quarter_counts (
    drug            TEXT NOT NULL,
    quarter         TEXT NOT NULL,
    n               INTEGER NOT NULL CHECK (n >= 0),
    PRIMARY KEY (drug, quarter)
);

CREATE TABLE IF NOT EXISTS event_quarter_counts (
    event           TEXT NOT NULL,
    quarter         TEXT NOT NULL,
    n               INTEGER NOT NULL CHECK (n >= 0),
    PRIMARY KEY (event, quarter)
);

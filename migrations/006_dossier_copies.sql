-- Persisted dossier copies: every verified dossier is kept as an immutable
-- record with an id, so a check can be linked to, printed and audited after the
-- tab that produced it is closed.
--
-- A row is never updated, and its identity is its content — the four key parts,
-- the two input revisions and a hash of the report itself. The newest copy for
-- a key is the current answer; because a read also compares both revisions
-- against the live database (app/repositories/dossier_repository.py), a copy
-- whose label was re-ingested or whose score row was recomputed reads as a miss
-- until the next write. A permalink therefore always shows exactly the figures
-- and the wording that were checked, even after the pair is recomputed.
CREATE TABLE IF NOT EXISTS investigation_dossier_copies (
    id                   BIGSERIAL PRIMARY KEY,
    drug                 TEXT NOT NULL,
    event                TEXT NOT NULL,
    mode                 TEXT NOT NULL,        -- 'all' | 'primary_suspect'
    investigation_type   TEXT NOT NULL,        -- 'comprehensive' | 'numeric_only'
    corpus_revision      TEXT NOT NULL,
    figures_fingerprint  TEXT NOT NULL,
    report_sha256        TEXT NOT NULL,
    signal_id            BIGINT,
    status               TEXT NOT NULL,        -- 'VERIFIED' | 'FLAGGED_WITH_WARNINGS'
    -- The score row's figures at the moment of the check, so the page can show
    -- the 2x2 and every derived number without reading today's row.
    figures              JSONB NOT NULL,
    report               JSONB NOT NULL,
    computed_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_investigation_dossier_copies_key UNIQUE (
        drug, event, mode, investigation_type,
        corpus_revision, figures_fingerprint, report_sha256
    )
);

-- "The current answer for this pair": the service's read path.
CREATE INDEX IF NOT EXISTS idx_investigation_dossier_copies_latest
    ON investigation_dossier_copies
    (drug, event, mode, investigation_type, computed_at DESC, id DESC);

-- "Every copy of this pair, newest first" — the audit question an operator
-- asks when a shared link's figures look different from the live page.
CREATE INDEX IF NOT EXISTS idx_investigation_dossier_copies_pair
    ON investigation_dossier_copies (drug, event, computed_at DESC);

-- The copies table replaces it as the live design, but the old table is
-- preserved under a backup name rather than dropped: a database that already
-- holds dossier rows from the previous release keeps them for inspection or
-- manual migration. The old schema predates this migration and is not
-- reproduced here, so its columns cannot be transformed automatically.
-- Idempotent: a missing table, or an already-renamed backup, is a no-op.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public'
                 AND table_name = 'investigation_dossiers')
       AND NOT EXISTS (SELECT 1 FROM information_schema.tables
                       WHERE table_schema = 'public'
                         AND table_name = 'investigation_dossiers_legacy') THEN
        ALTER TABLE investigation_dossiers
            RENAME TO investigation_dossiers_legacy;
    END IF;
END
$$;

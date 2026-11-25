-- Provenance for every ingest run: what the published figures were built from.
--
-- archive_sha256s  quarter -> SHA-256 of the FAERS ASCII archive that quarter's
--                  rows were parsed from. A run may cover several quarters and
--                  a quarter may be re-loaded, so the map is per run and the
--                  newest run that recorded a quarter wins when reading.
-- code_revision    the commit the parser/loader ran from (with "-dirty" when
--                  the working tree differed), so a figure can be traced to
--                  the code that produced it and not only to the data.
--
-- Both are nullable/empty for runs that predate this migration or that were
-- fed a directory instead of an archive; the pages say "not recorded" rather
-- than inventing a value.
ALTER TABLE ingest_runs
    ADD COLUMN IF NOT EXISTS archive_sha256s JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS code_revision   TEXT;

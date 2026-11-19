-- The product name each ingested label uses for itself.
--
-- The citation gate accepts a quoted sentence that names the drug, the
-- reaction, or the drug's own label name (app/verification/claim_verifier.py).
-- That last allowance used to come from the five curated reference SPLs alone,
-- so every other ingested label still had to lean on the reaction term: a brand
-- label that says "RUXIENCE may cause ..." never names RITUXIMAB.
--
-- The resolver already fetches the product title when it discovers a label
-- (DailyMedClient.resolve_set_id), and the XML itself carries one. This table
-- keeps that name per drug, written at ingest, so brand-only quotes count for
-- every ingested label rather than only the curated five.
CREATE TABLE IF NOT EXISTS label_products (
    drug          TEXT PRIMARY KEY,
    set_id        TEXT NOT NULL,
    product_name  TEXT NOT NULL,        -- the label's leading name, e.g. 'RUXIENCE'
    spl_title     TEXT,                 -- the title DailyMed returned, as fetched
    resolved_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Schema for the search reindex sandbox bundle store.
-- Runs once on first database initialisation through the Postgres
-- entrypoint init directory. The table shapes mirror
-- workspace/app/storage_adapter.py so the in-memory bundle and the
-- persisted bundle describe the same corpus.

CREATE TABLE IF NOT EXISTS synonym_graph (
    surface TEXT PRIMARY KEY,
    canonical TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    old_id BIGINT PRIMARY KEY,
    new_id INTEGER,
    category TEXT NOT NULL,
    popularity DOUBLE PRECISION NOT NULL
        CHECK (popularity >= 0 AND popularity <= 1),
    deleted BOOLEAN NOT NULL DEFAULT FALSE,
    tokens JSONB NOT NULL,
    features JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
    segment_id INTEGER NOT NULL,
    index_version INTEGER NOT NULL,
    doc_ids JSONB NOT NULL,
    PRIMARY KEY (index_version, segment_id)
);

CREATE TABLE IF NOT EXISTS postings (
    term TEXT NOT NULL,
    doc_id INTEGER NOT NULL,
    tf INTEGER NOT NULL CHECK (tf > 0),
    PRIMARY KEY (term, doc_id)
);

CREATE TABLE IF NOT EXISTS doc_values (
    doc_id INTEGER PRIMARY KEY,
    category TEXT NOT NULL,
    popularity DOUBLE PRECISION NOT NULL,
    length INTEGER NOT NULL CHECK (length >= 0)
);

CREATE TABLE IF NOT EXISTS feature_rows (
    doc_id INTEGER PRIMARY KEY,
    vector JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS alias_state (
    alias_name TEXT PRIMARY KEY,
    serving_version INTEGER NOT NULL,
    index_checksum TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS migration_runs (
    run_id BIGSERIAL PRIMARY KEY,
    from_version INTEGER NOT NULL,
    to_version INTEGER NOT NULL,
    live_documents INTEGER NOT NULL,
    shadow_mismatches INTEGER NOT NULL,
    checksum TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS drift_reports (
    report_id BIGSERIAL PRIMARY KEY,
    run_id BIGINT REFERENCES migration_runs (run_id),
    query_count INTEGER NOT NULL,
    mismatch_count INTEGER NOT NULL,
    payload JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS cache_invalidations (
    invalidation_id BIGSERIAL PRIMARY KEY,
    namespace TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS postings_doc_idx ON postings (doc_id);
CREATE INDEX IF NOT EXISTS documents_category_idx
    ON documents (category);
CREATE INDEX IF NOT EXISTS documents_new_id_idx
    ON documents (new_id);

-- Single initialisation script for the search reindex bundle store.
-- Runs once on first PostgreSQL 16.4 database initialisation
-- through the entrypoint init directory. Schema and seed rows
-- live in this one file so the database shape has one source.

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

INSERT INTO synonym_graph (surface, canonical) VALUES
    ('autos', 'car'),
    ('automobile', 'car'),
    ('phones', 'phone'),
    ('mobiles', 'phone'),
    ('bikes', 'bicycle'),
    ('laptops', 'notebook'),
    ('movies', 'film'),
    ('songs', 'track')
ON CONFLICT (surface) DO UPDATE SET canonical = EXCLUDED.canonical;

INSERT INTO alias_state (alias_name, serving_version, index_checksum)
VALUES ('search', 1, NULL)
ON CONFLICT (alias_name) DO NOTHING;

INSERT INTO segments (segment_id, index_version, doc_ids) VALUES
    (0, 1, '[]'::jsonb),
    (1, 1, '[]'::jsonb),
    (2, 1, '[]'::jsonb),
    (3, 1, '[]'::jsonb),
    (4, 1, '[]'::jsonb),
    (5, 1, '[]'::jsonb),
    (6, 1, '[]'::jsonb),
    (7, 1, '[]'::jsonb)
ON CONFLICT (index_version, segment_id) DO NOTHING;

INSERT INTO cache_invalidations (namespace, reason)
VALUES ('v1', 'initialisation')
ON CONFLICT DO NOTHING;

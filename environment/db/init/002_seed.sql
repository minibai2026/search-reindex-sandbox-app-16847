-- Seed rows for the migration window: the v2 synonym graph, the
-- alias pointing at v1 before any cutover, and the v1 segment
-- layout placeholders. Document and posting rows arrive with the
-- first persisted bundle, not with initialisation.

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

"""Postgres and Redis shapes that mirror the in-memory bundle.

The sandbox environment runs real Postgres and Redis services
beside the solver container. This module is the contract between
the bundle and those services: the table definitions the init
scripts create, the parameterised statements a writer would use
to persist a built bundle, and the Redis keyspace layout for the
version-namespaced query cache.

Only the Python standard library is used. No database driver is
imported and no connection is opened from migration code, which
keeps the offline grading path free of third-party packages and
their licences. Statements are returned as text plus parameter
tuples, ready for any driver the operator chooses to attach.
"""
import json

SCHEMA_DDL = (
    "CREATE TABLE IF NOT EXISTS synonym_graph ("
    " surface TEXT PRIMARY KEY,"
    " canonical TEXT NOT NULL"
    ")",
    "CREATE TABLE IF NOT EXISTS documents ("
    " old_id BIGINT PRIMARY KEY,"
    " new_id INTEGER,"
    " category TEXT NOT NULL,"
    " popularity DOUBLE PRECISION NOT NULL"
    " CHECK (popularity >= 0 AND popularity <= 1),"
    " deleted BOOLEAN NOT NULL DEFAULT FALSE,"
    " tokens JSONB NOT NULL,"
    " features JSONB NOT NULL"
    ")",
    "CREATE TABLE IF NOT EXISTS segments ("
    " segment_id INTEGER PRIMARY KEY,"
    " index_version INTEGER NOT NULL,"
    " doc_ids JSONB NOT NULL"
    ")",
    "CREATE TABLE IF NOT EXISTS postings ("
    " term TEXT NOT NULL,"
    " doc_id INTEGER NOT NULL,"
    " tf INTEGER NOT NULL CHECK (tf > 0),"
    " PRIMARY KEY (term, doc_id)"
    ")",
    "CREATE TABLE IF NOT EXISTS doc_values ("
    " doc_id INTEGER PRIMARY KEY,"
    " category TEXT NOT NULL,"
    " popularity DOUBLE PRECISION NOT NULL,"
    " length INTEGER NOT NULL CHECK (length >= 0)"
    ")",
    "CREATE TABLE IF NOT EXISTS feature_rows ("
    " doc_id INTEGER PRIMARY KEY,"
    " vector JSONB NOT NULL"
    ")",
    "CREATE TABLE IF NOT EXISTS alias_state ("
    " alias_name TEXT PRIMARY KEY,"
    " serving_version INTEGER NOT NULL,"
    " index_checksum TEXT,"
    " updated_at TIMESTAMPTZ NOT NULL DEFAULT now()"
    ")",
    "CREATE TABLE IF NOT EXISTS migration_runs ("
    " run_id BIGSERIAL PRIMARY KEY,"
    " from_version INTEGER NOT NULL,"
    " to_version INTEGER NOT NULL,"
    " live_documents INTEGER NOT NULL,"
    " shadow_mismatches INTEGER NOT NULL,"
    " checksum TEXT,"
    " started_at TIMESTAMPTZ NOT NULL DEFAULT now()"
    ")",
    "CREATE TABLE IF NOT EXISTS drift_reports ("
    " report_id BIGSERIAL PRIMARY KEY,"
    " run_id BIGINT REFERENCES migration_runs (run_id),"
    " query_count INTEGER NOT NULL,"
    " mismatch_count INTEGER NOT NULL,"
    " payload JSONB NOT NULL"
    ")",
    "CREATE TABLE IF NOT EXISTS cache_invalidations ("
    " invalidation_id BIGSERIAL PRIMARY KEY,"
    " namespace TEXT NOT NULL,"
    " reason TEXT NOT NULL,"
    " created_at TIMESTAMPTZ NOT NULL DEFAULT now()"
    ")",
    "CREATE INDEX IF NOT EXISTS postings_doc_idx"
    " ON postings (doc_id)",
    "CREATE INDEX IF NOT EXISTS documents_category_idx"
    " ON documents (category)",
)

TABLES = (
    "synonym_graph",
    "documents",
    "segments",
    "postings",
    "doc_values",
    "feature_rows",
    "alias_state",
    "migration_runs",
    "drift_reports",
    "cache_invalidations",
)


def upsert_document_statement(doc, new_id):
    """Parameterised upsert for one migrated document row."""
    sql = (
        "INSERT INTO documents"
        " (old_id, new_id, category, popularity, deleted,"
        " tokens, features)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)"
        " ON CONFLICT (old_id) DO UPDATE SET"
        " new_id = EXCLUDED.new_id,"
        " category = EXCLUDED.category,"
        " popularity = EXCLUDED.popularity,"
        " deleted = EXCLUDED.deleted,"
        " tokens = EXCLUDED.tokens,"
        " features = EXCLUDED.features"
    )
    params = (
        doc["old_id"],
        new_id,
        doc["category"],
        doc["popularity"],
        False,
        json.dumps(doc["tokens"]),
        json.dumps(doc.get("features", [])),
    )
    return sql, params


def insert_posting_statements(index):
    """One parameterised insert per posting entry in the bundle."""
    sql = (
        "INSERT INTO postings (term, doc_id, tf) VALUES (%s, %s, %s)"
        " ON CONFLICT (term, doc_id) DO UPDATE SET tf = EXCLUDED.tf"
    )
    statements = []
    for term in index["terms"]:
        for doc_id, tf in index["postings"][term]:
            statements.append((sql, (term, doc_id, tf)))
    return statements


def alias_swap_statement(version, checksum, alias_name="search"):
    """Atomic alias move as a single upsert statement."""
    sql = (
        "INSERT INTO alias_state"
        " (alias_name, serving_version, index_checksum, updated_at)"
        " VALUES (%s, %s, %s, now())"
        " ON CONFLICT (alias_name) DO UPDATE SET"
        " serving_version = EXCLUDED.serving_version,"
        " index_checksum = EXCLUDED.index_checksum,"
        " updated_at = now()"
    )
    return sql, (alias_name, version, checksum)


def bundle_statements(index):
    """Every statement needed to persist one built v2 bundle."""
    statements = []
    features = index.get("features", {})
    for doc in index["docs"]:
        row = dict(doc)
        row["features"] = features.get(str(doc["id"]), [])
        statements.append(upsert_document_statement(row, doc["id"]))
    statements.extend(insert_posting_statements(index))
    statements.append(alias_swap_statement(2, index.get("checksum")))
    return statements


class RedisKeyspace:
    """Key layout for the version-namespaced query cache.

    Keys carry the index version as their first segment, so the
    v1 and v2 namespaces can coexist during the migration window
    and invalidation is a prefix operation per namespace.
    """

    def __init__(self, alias_name="search"):
        self.alias_name = alias_name

    def prefix(self, version):
        return "{}:v{}:".format(self.alias_name, version)

    def query_key(self, version, terms):
        return self.prefix(version) + " ".join(terms)

    def invalidation_pattern(self, version):
        return self.prefix(version) + "*"

    def alias_key(self):
        return self.alias_name + ":alias"

    def config(self):
        """Cache service settings mirrored by the compose file."""
        return {
            "image": "redis:7.2-alpine",
            "port": 6379,
            "appendonly": True,
            "maxmemory": "256mb",
            "maxmemory_policy": "allkeys-lru",
            "databases": 4,
        }


def postgres_config(environment=None):
    """Connection settings for the bundle store, without secrets.

    Values come from the caller's environment mapping. Credential
    material is never defaulted or returned by this helper; the
    compose file injects it into the database service only.
    """
    env = dict(environment or {})
    return {
        "image": "postgres:16-alpine",
        "host": env.get("SEARCH_DB_HOST", "db"),
        "port": int(env.get("SEARCH_DB_PORT", "5432")),
        "database": env.get("SEARCH_DB_NAME", "search_reindex"),
        "user": env.get("SEARCH_DB_USER", "sandbox"),
        "init_scripts": [
            "environment/db/init/001_schema.sql",
            "environment/db/init/002_seed.sql",
        ],
    }


class InMemoryStore:
    """Bundle and alias store with the same semantics as the schema.

    Used by offline checks that exercise alias moves without a
    database connection. Cache keys registered against a namespace
    are tracked so invalidation behaviour can be observed.
    """

    def __init__(self):
        self._bundles = {}
        self._alias = {"serving_version": 1, "index_checksum": None}
        self._cache_keys = set()
        self.invalidations = []

    def put_bundle(self, version, index):
        self._bundles[version] = index
        return index.get("checksum")

    def get_bundle(self, version):
        return self._bundles[version]

    def register_cache_key(self, key):
        self._cache_keys.add(key)
        return key

    def cache_keys(self):
        return sorted(self._cache_keys)

    def swap_alias(self, version, checksum):
        """Move the alias, invalidate cached answers, record both.

        Cache entries belong to the namespace and id space of the
        version that produced them, so an alias move drops every
        registered key instead of carrying answers across.
        """
        dropped = len(self._cache_keys)
        self._cache_keys = set()
        self.invalidations.append({
            "namespace": "v{}".format(version),
            "reason": "alias move",
            "dropped_keys": dropped,
        })
        self._alias = {
            "serving_version": version,
            "index_checksum": checksum,
        }
        return dict(self._alias)

    def alias(self):
        return dict(self._alias)

    def schema_report(self):
        return {
            "tables": list(TABLES),
            "ddl_statements": len(SCHEMA_DDL),
            "postgres": postgres_config(),
            "redis": RedisKeyspace().config(),
        }

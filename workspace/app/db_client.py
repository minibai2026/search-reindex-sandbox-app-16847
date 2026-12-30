"""Live Postgres access for the migrated search bundle.

The compose stack runs a real PostgreSQL 16.4 service beside the
application. When PGHOST is present in the environment this module
opens a real TCP connection through the pg8000 DB-API driver,
executes parameterised SQL inside a transaction, and closes the
cursor and the connection in a finally block on every path. When
PGHOST is absent the helpers report a not configured state and open
nothing, which keeps plain unit runs on a developer machine free of
service dependencies while the live stack exercises the real wire
protocol end to end.

Persisting a bundle replaces the previous v2 rows in one
transaction: documents, postings, columnar document values, feature
rows, v2 segments, the synonym graph and the alias record move
together, and a migration run row records the outcome. Readers can
then verify row counts and table shapes directly against the
database instead of trusting the in-memory bundle.
"""
import json
import os

import pg8000.dbapi

DRIVER_NAME = "pg8000.dbapi"
DEFAULT_PORT = 5432
TABLES = (
    "synonym_graph",
    "documents",
    "segments",
    "postings",
    "doc_values",
    "feature_rows",
    "alias_state",
    "migration_runs",
)


def settings(environment=None):
    """Connection settings from the environment, secrets excluded.

    The password is read only inside connect() and is never part of
    the dictionary returned here, so summaries and health payloads
    can carry these settings safely.
    """
    env = os.environ if environment is None else environment
    host = env.get("PGHOST") or env.get("SEARCH_DB_HOST") or ""
    return {
        "driver": DRIVER_NAME,
        "configured": bool(host),
        "host": host,
        "port": int(env.get("PGPORT") or env.get("SEARCH_DB_PORT")
                    or DEFAULT_PORT),
        "database": (env.get("PGDATABASE") or env.get("SEARCH_DB_NAME")
                     or "search_reindex"),
        "user": env.get("PGUSER") or env.get("SEARCH_DB_USER") or "sandbox",
    }


def connect(environment=None):
    """Open one real pg8000 connection to the configured server."""
    env = os.environ if environment is None else environment
    cfg = settings(env)
    if not cfg["configured"]:
        raise RuntimeError("PGHOST is not configured")
    return pg8000.dbapi.connect(
        host=cfg["host"],
        port=cfg["port"],
        database=cfg["database"],
        user=cfg["user"],
        password=env.get("PGPASSWORD") or env.get("SEARCH_DB_PASSWORD")
        or "",
        timeout=10,
    )


def health(environment=None):
    """Probe the server with SELECT 1 when PGHOST is configured."""
    cfg = settings(environment)
    if not cfg["configured"]:
        return {"configured": False, "ok": None, "driver": DRIVER_NAME}
    connection = connect(environment)
    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT 1")
        row = cursor.fetchone()
        return {"configured": True, "ok": bool(row and row[0] == 1),
                "driver": DRIVER_NAME, "host": cfg["host"],
                "database": cfg["database"]}
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()


def _execute(cursor, sql, params=()):
    cursor.execute(sql, params)


def persist_index(index, environment=None):
    """Write one built v2 bundle into Postgres in one transaction.

    Returns the row counts written per table. Without PGHOST the
    call is a no-op report so offline runs stay deterministic.
    """
    cfg = settings(environment)
    if not cfg["configured"]:
        return {"configured": False, "persisted": False, "counts": {}}
    connection = connect(environment)
    cursor = None
    counts = {}
    try:
        cursor = connection.cursor()
        for table in ("postings", "doc_values", "feature_rows"):
            _execute(cursor, "DELETE FROM " + table)
        _execute(cursor,
                 "DELETE FROM segments WHERE index_version = %s", (2,))
        _execute(cursor, "DELETE FROM documents")
        _execute(cursor, "DELETE FROM synonym_graph")
        features = index.get("features", {})
        for surface, canonical in sorted(
                index.get("synonyms", {}).items()):
            _execute(
                cursor,
                "INSERT INTO synonym_graph (surface, canonical)"
                " VALUES (%s, %s)",
                (surface, canonical))
        counts["synonym_graph"] = len(index.get("synonyms", {}))
        for doc in index["docs"]:
            _execute(
                cursor,
                "INSERT INTO documents (old_id, new_id, category,"
                " popularity, deleted, tokens, features) VALUES"
                " (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)",
                (doc["old_id"], doc["id"], doc["category"],
                 doc["popularity"], False, json.dumps(doc["tokens"]),
                 json.dumps(features.get(str(doc["id"]), []))))
        counts["documents"] = len(index["docs"])
        posting_rows = 0
        for term in index["terms"]:
            for doc_id, tf in index["postings"][term]:
                _execute(
                    cursor,
                    "INSERT INTO postings (term, doc_id, tf)"
                    " VALUES (%s, %s, %s)",
                    (term, doc_id, tf))
                posting_rows += 1
        counts["postings"] = posting_rows
        columns = index["doc_values"]
        for position, doc in enumerate(index["docs"]):
            _execute(
                cursor,
                "INSERT INTO doc_values (doc_id, category,"
                " popularity, length) VALUES (%s, %s, %s, %s)",
                (doc["id"], columns["category"][position],
                 columns["popularity"][position],
                 columns["length"][position]))
            _execute(
                cursor,
                "INSERT INTO feature_rows (doc_id, vector)"
                " VALUES (%s, %s::jsonb)",
                (doc["id"],
                 json.dumps(features.get(str(doc["id"]), []))))
        counts["doc_values"] = len(index["docs"])
        counts["feature_rows"] = len(index["docs"])
        for segment in index["segments"]:
            _execute(
                cursor,
                "INSERT INTO segments (segment_id, index_version,"
                " doc_ids) VALUES (%s, %s, %s::jsonb)",
                (segment["segment_id"], 2,
                 json.dumps(segment["doc_ids"])))
        counts["segments"] = len(index["segments"])
        _execute(
            cursor,
            "INSERT INTO alias_state (alias_name, serving_version,"
            " index_checksum, updated_at) VALUES (%s, %s, %s, now())"
            " ON CONFLICT (alias_name) DO UPDATE SET"
            " serving_version = EXCLUDED.serving_version,"
            " index_checksum = EXCLUDED.index_checksum,"
            " updated_at = now()",
            ("search", 2, index.get("checksum")))
        counts["alias_state"] = 1
        _execute(
            cursor,
            "INSERT INTO migration_runs (from_version, to_version,"
            " live_documents, shadow_mismatches, checksum)"
            " VALUES (%s, %s, %s, %s, %s)",
            (1, 2, len(index["docs"]), 0, index.get("checksum")))
        counts["migration_runs"] = 1
        connection.commit()
        return {"configured": True, "persisted": True, "counts": counts}
    except Exception:
        connection.rollback()
        raise
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()


def fetch_counts(environment=None):
    """Live row counts per bundle table, read back from Postgres."""
    cfg = settings(environment)
    if not cfg["configured"]:
        return {"configured": False, "counts": {}}
    connection = connect(environment)
    cursor = None
    try:
        cursor = connection.cursor()
        counts = {}
        for table in TABLES:
            if table == "segments":
                cursor.execute(
                    "SELECT count(*) FROM segments"
                    " WHERE index_version = %s", (2,))
            elif table == "migration_runs":
                cursor.execute(
                    "SELECT count(*) FROM migration_runs"
                    " WHERE to_version = %s", (2,))
            else:
                cursor.execute("SELECT count(*) FROM " + table)
            counts[table] = int(cursor.fetchone()[0])
        return {"configured": True, "counts": counts}
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()


def table_columns(table, environment=None):
    """Column names of one table from information_schema."""
    if table not in TABLES and table not in (
            "drift_reports", "cache_invalidations"):
        raise ValueError("unknown table: " + str(table))
    cfg = settings(environment)
    if not cfg["configured"]:
        return []
    connection = connect(environment)
    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = %s ORDER BY ordinal_position",
            (table,))
        return [row[0] for row in cursor.fetchall()]
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()

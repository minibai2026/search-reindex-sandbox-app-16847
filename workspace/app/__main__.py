"""Application entrypoint for the search reindex sandbox.

Running ``python3 -m app`` from the workspace directory prints one
JSON line describing the starting state and a runtime probe that
exercises every business module in the package: fixtures, the v1
reader, the scanner, the dual indexer, the tokenizer, the v2
builder, the ranker, the feature store, the drift verifier, the
alias router, the query facade, the storage adapter, the live
Postgres and Redis clients, the HTTP route table and the public
migration facade. No module is decorative; each one runs here.

Running ``python3 -m app serve`` starts the real TCP HTTP service
instead. The service receives injected callbacks from this module,
and each callback resolves the public migration functions at call
time, so the wire behaviour always matches the installed repair
strategy. Migration through the service persists the built bundle
to Postgres when PGHOST is configured and caches search answers
in Redis when REDIS_HOST is configured.
"""
import json
import os
import sys

from . import (
    MODULES,
    PACKAGE_VERSION,
    alias_router,
    backfill_scanner,
    bm25_ranker,
    cache_client,
    db_client,
    drift_verifier,
    dual_indexer,
    feature_store,
    fixtures,
    http_service,
    inverted_index_v1,
    inverted_index_v2,
    migrate,
    query_api,
    storage_adapter,
    tokenizer,
)

_STATE = {"index": None, "old": None}


def _safe(call, fallback):
    try:
        return call()
    except Exception as error:
        return {"error": type(error).__name__, "fallback": fallback}


def _probe(old, queries):
    """Exercise every business module once and report the shapes."""
    bundle = inverted_index_v1.V1Bundle(old)
    scanner = backfill_scanner.BackfillScanner(bundle, batch_size=64)
    dual = dual_indexer.DualIndexer(
        bundle.synonyms, segment_count=bundle.segment_count)
    for batch in scanner.batches():
        dual.apply_batch(batch)
    builder = inverted_index_v2.V2Builder(
        bundle.synonyms, segment_count=bundle.segment_count)
    builder.add_records(dual.staged_docs())
    built = builder.finalize()
    view = inverted_index_v2.V2Index(built)
    ranker = bm25_ranker.BM25Ranker(built)
    features = feature_store.FeatureStore.from_index(built)
    service = query_api.QueryService(built)
    state = alias_router.initial_state(old.get("cache", {}))
    router = alias_router.AliasRouter(state)
    try:
        verified = bool(inverted_index_v2.verify_v2(built))
    except ValueError:
        verified = False
    try:
        moved = alias_router.cutover(state, built)
        serving = moved["serving_version"]
    except ValueError:
        serving = state["serving_version"]
    sample_query = queries[0] if queries else ["car"]
    return {
        "bundle": bundle.summary(),
        "scanner": scanner.progress(),
        "dual_indexer": dual.report(),
        "tokenizer_terms": tokenizer.query_terms(
            sample_query, bundle.synonyms),
        "vocabulary_size": len(tokenizer.vocabulary_of(
            [doc["tokens"] for doc in bundle.live_docs()[:20]],
            bundle.synonyms)),
        "built_doc_count": view.doc_count,
        "built_terms": len(view.terms()),
        "term_df_sample": dict(list(
            inverted_index_v2.term_document_frequency(built).items())[:3]),
        "corpus_length": inverted_index_v2.corpus_length(built),
        "verified": verified,
        "ranker_hits": _safe(lambda: len(ranker.search(sample_query, k=5)), 0),
        "feature_dimension": features.dimension(),
        "feature_alignment": features.alignment_report(view.doc_count),
        "shadow": _safe(lambda: drift_verifier.shadow_compare(old, built, queries[:10]), None),
        "statistics_drift": _safe(lambda: drift_verifier.statistics_drift(old, built), None),
        "alias_serving_version": serving,
        "router_version": router.serving_version,
        "query_cache": service.cache_report(),
        "storage": storage_adapter.InMemoryStore().schema_report(),
        "bundle_statements": len(
            storage_adapter.bundle_statements(built)),
        "facade_terms": migrate.normalize_tokens(
            sample_query, bundle.synonyms),
        "facade_cache_key": migrate.cache_key(
            2, sample_query, bundle.synonyms),
        "postgres": db_client.settings(),
        "redis": cache_client.settings(),
        "http_routes": http_service.route_table(),
    }


def summarise():
    """Return the starting-state summary as a plain dictionary."""
    old = fixtures.make_old_index()
    queries = fixtures.make_queries()
    plan = migrate.migration_plan(old)
    live = sum(1 for doc in old["docs"] if not doc["deleted"])
    return {
        "package_version": PACKAGE_VERSION,
        "format": old["format"],
        "version": old["version"],
        "tokenizer": old["tokenizer"],
        "synonyms_version": old["synonyms_version"],
        "documents": len(old["docs"]),
        "live_documents": live,
        "tombstoned_documents": len(old["docs"]) - live,
        "segments": len(old["segments"]),
        "replay_queries": len(queries),
        "stale_doc_count": old["stats"]["doc_count"],
        "cache_entries": len(old["cache"]),
        "modules": list(MODULES),
        "plan": plan,
        "probe": _probe(old, queries),
        "migration": "pending",
    }


def _ensure_index():
    """Build the serving index through the public facade, once."""
    if _STATE["index"] is None:
        from . import migrate as facade

        old = fixtures.make_old_index()
        _STATE["old"] = old
        _STATE["index"] = facade.build_v2(old)
    return _STATE["index"]


def _health():
    postgres = db_client.health()
    cache = cache_client.health()
    ok = True
    if postgres["configured"] and not postgres["ok"]:
        ok = False
    if cache["configured"] and not cache["ok"]:
        ok = False
    return {"ok": ok, "status": "ok" if ok else "degraded",
            "postgres": postgres, "redis": cache,
            "version": PACKAGE_VERSION}


def _migrate(request):
    from . import migrate as facade

    doc_count = int(request.get("doc_count") or 480)
    old = fixtures.make_old_index(doc_count=doc_count)
    queries = fixtures.make_queries()
    outcome = facade.migrate_and_cutover(old, queries)
    index = outcome["index"]
    _STATE["old"] = old
    _STATE["index"] = index
    persisted = db_client.persist_index(index)
    cache_client.invalidate_namespace(1)
    sample = facade.bm25_search(index, ["car", "road"], k=5)
    key = facade.cache_key(2, ["car", "road"], index.get("synonyms"))
    cached = cache_client.cache_search_result(
        "search:" + key, {"hits": sample})
    return {
        "version": index["version"],
        "tokenizer": index["tokenizer"],
        "doc_count": index["stats"]["doc_count"],
        "avgdl": index["stats"]["avgdl"],
        "terms": len(index["terms"]),
        "checksum": index["checksum"],
        "cache_namespace": index["cache_namespace"],
        "shadow": outcome["shadow"],
        "state": outcome["state"],
        "persisted": persisted,
        "cache": cached,
        "cache_key": key,
    }


def _search(terms, k):
    from . import migrate as facade

    index = _ensure_index()
    key = facade.cache_key(2, terms, index.get("synonyms"))
    cached = cache_client.read_search_result("search:" + key)
    hits = facade.bm25_search(index, terms, k=k)
    if cached is None or cached.get("hits") != hits:
        cache_client.cache_search_result("search:" + key,
                                         {"hits": hits})
    return {"query": terms, "cache_key": key, "hits": hits,
            "doc_count": index["stats"]["doc_count"]}


def _recommend(seed, k):
    from . import migrate as facade

    index = _ensure_index()
    return {"seed": seed,
            "hits": facade.recommend(index, seed, k=k)}


def _stats():
    index = _ensure_index()
    return {"version": index["version"], "stats": index["stats"],
            "terms": len(index["terms"]),
            "checksum": index["checksum"],
            "cache_namespace": index["cache_namespace"],
            "postgres_counts": db_client.fetch_counts()}


def callbacks():
    """Injected operation callbacks for the HTTP service."""
    return {
        "health": _health,
        "summary": summarise,
        "stats": _stats,
        "search": _search,
        "recommend": _recommend,
        "migrate": _migrate,
    }


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "serve":
        host = os.environ.get("API_HOST", "0.0.0.0")
        port = int(os.environ.get("API_PORT", "8080"))
        http_service.serve(host, port, callbacks())
        return 0
    print(json.dumps(summarise(), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

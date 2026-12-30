"""Public migration facade for the search reindex task.

The v1 bundle couples tokenizer version, synonym version, document
id space, segment layout, BM25 statistics, recommendation features
and the query cache namespace. A correct migration moves every one
of those to the v2 definitions together; changing only the version
field is not a migration.

This facade wires the platform modules into one run. The bundle is
read through inverted_index_v1, walked by backfill_scanner in
resumable batches, staged by dual_indexer under the v2 tokenizer,
and assembled by inverted_index_v2. Reads delegate to query_api,
shadow comparison to drift_verifier, and alias moves to
alias_router. The contract for each function is stated in
instruction.md and exercised by the grading tests through this
module only.
"""
from . import alias_router, drift_verifier, query_api, tokenizer
from .backfill_scanner import BackfillScanner
from .dual_indexer import DualIndexer
from .inverted_index_v1 import V1Bundle
from .inverted_index_v2 import V2Builder, verify_v2 as _verify_v2

BACKFILL_BATCH_SIZE = 64


def normalize_tokens(tokens, synonyms):
    """Lower-case tokens, map synonyms to canonical forms, drop empties.

    Duplicate tokens are preserved because term frequency depends
    on them.
    """
    return tokenizer.normalize_tokens(tokens, synonyms)


def migration_plan(old):
    """Describe the migration run for one v1 bundle without running it."""
    bundle = V1Bundle(old)
    summary = bundle.summary()
    scanner = BackfillScanner(bundle, batch_size=BACKFILL_BATCH_SIZE)
    return {
        "from_version": 1,
        "to_version": 2,
        "tokenizer_from": "tok-v1",
        "tokenizer_to": "tok-v2",
        "documents": summary["documents"],
        "live_documents": summary["live_documents"],
        "tombstoned_documents": summary["tombstoned_documents"],
        "segments": summary["segments"],
        "batch_size": BACKFILL_BATCH_SIZE,
        "planned_batches": (
            (scanner.total + BACKFILL_BATCH_SIZE - 1)
            // BACKFILL_BATCH_SIZE) if scanner.total else 0,
        "cache_entries_to_invalidate": summary["cache_entries"],
        "steps": [
            "scan live documents in resumable batches",
            "stage normalized records with the dual indexer",
            "assemble the v2 bundle and stamp its checksum",
            "shadow-compare replay queries against the v1 recall set",
            "move the alias and invalidate the v1 cache namespace",
        ],
    }


def build_v2(old):
    """Build the complete v2 index from a v1 bundle without mutating it."""
    bundle = V1Bundle(old)
    scanner = BackfillScanner(bundle, batch_size=BACKFILL_BATCH_SIZE)
    dual = DualIndexer(bundle.synonyms,
                       segment_count=bundle.segment_count)
    for batch in scanner.batches():
        dual.apply_batch(batch)
    builder = V2Builder(
        bundle.synonyms,
        segment_count=bundle.segment_count,
    )
    builder.add_records(dual.staged_docs())
    return builder.finalize()


def verify_v2(index):
    """Return True for a consistent v2 index, else raise ValueError."""
    return _verify_v2(index)


def bm25_search(index, query_tokens, k=10):
    """Rank v2 documents with BM25 (k1=1.5, b=0.75), ties by doc id."""
    return query_api.search_index(index, query_tokens, k=k)


def recommend(index, seed_doc_id, k=5):
    """Rank other documents by cosine similarity of migrated features."""
    return query_api.recommend_docs(index, seed_doc_id, k=k)


def shadow_compare(old, new, queries):
    """Compare live-document result sets before and after migration."""
    return drift_verifier.shadow_compare(old, new, queries)


def cache_key(version, query_tokens, synonyms=None):
    """Build a version-namespaced cache key from normalized query terms."""
    return tokenizer.build_cache_key(version, query_tokens, synonyms)


def cutover(state, new_index):
    """Switch serving to a verified v2 index and invalidate the cache."""
    return alias_router.cutover(state, new_index)


def rollback(state, old_index):
    """Switch serving back to the v1 bundle and invalidate the cache."""
    return alias_router.rollback(state, old_index)


def migrate_and_cutover(old, queries):
    """Build v2, shadow-compare it, and cut over only on a clean report."""
    new_index = build_v2(old)
    report = shadow_compare(old, new_index, queries)
    if not report["ok"]:
        raise RuntimeError("shadow comparison reported mismatches")
    state = cutover(
        {"serving_version": 1, "cache": dict(old.get("cache", {})),
         "history": []},
        new_index,
    )
    return {"index": new_index, "shadow": report, "state": state}

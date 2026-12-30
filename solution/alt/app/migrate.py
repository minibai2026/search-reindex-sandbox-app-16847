"""Public migration facade, alternative rebuild strategy.

The incremental dual-write pipeline is bypassed rather than
repaired: every contract function delegates to the clean-room
rebuild in rebuild.py, which groups live documents once and
derives the whole v2 bundle from that grouping. Stale statistics,
segment layout and cache contents from the v1 bundle are never
read, so they cannot contaminate the result. The migration plan
is still derived from the bundle reader so operators see the same
counts whichever strategy runs.
"""
from . import rebuild
from .backfill_scanner import BackfillScanner
from .inverted_index_v1 import V1Bundle

BACKFILL_BATCH_SIZE = 64

normalize_tokens = rebuild.normalize_tokens
build_v2 = rebuild.build_v2
verify_v2 = rebuild.verify_v2
bm25_search = rebuild.bm25_search
recommend = rebuild.recommend
shadow_compare = rebuild.shadow_compare
cache_key = rebuild.cache_key
cutover = rebuild.cutover
rollback = rebuild.rollback
migrate_and_cutover = rebuild.migrate_and_cutover


def migration_plan(old):
    """Describe the rebuild run for one v1 bundle without running it."""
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
            "group live documents in ascending old-id order",
            "rebuild postings, statistics and feature rows in one pass",
            "stamp the canonical checksum",
            "shadow-compare replay queries against the v1 recall set",
            "move the alias and invalidate the v1 cache namespace",
        ],
    }

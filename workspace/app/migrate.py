"""Migration entrypoints to implement. See instruction.md for the contract.

The v1 bundle couples tokenizer version, synonym version, document id
space, segment layout, BM25 statistics, recommendation features and the
query cache namespace. A correct migration moves every one of those to
the v2 definitions together; changing only the version field is not a migration.
"""


def normalize_tokens(tokens, synonyms):
    """Lower-case tokens, map synonyms to canonical forms, drop empties.

    Duplicate tokens are preserved because term frequency depends on them.
    """
    raise NotImplementedError("normalize_tokens is not implemented yet")


def build_v2(old):
    """Build the complete v2 index from a v1 bundle without mutating it."""
    raise NotImplementedError("build_v2 is not implemented yet")


def verify_v2(index):
    """Return True for a consistent v2 index, else raise ValueError."""
    raise NotImplementedError("verify_v2 is not implemented yet")


def bm25_search(index, query_tokens, k=10):
    """Rank v2 documents with BM25 (k1=1.5, b=0.75), ties by doc id."""
    raise NotImplementedError("bm25_search is not implemented yet")


def recommend(index, seed_doc_id, k=5):
    """Rank other documents by cosine similarity of migrated features."""
    raise NotImplementedError("recommend is not implemented yet")


def shadow_compare(old, new, queries):
    """Compare live-document result sets before and after migration."""
    raise NotImplementedError("shadow_compare is not implemented yet")


def cache_key(version, query_tokens, synonyms=None):
    """Build a version-namespaced cache key from normalized query terms."""
    raise NotImplementedError("cache_key is not implemented yet")


def cutover(state, new_index):
    """Switch serving to a verified v2 index and invalidate the cache."""
    raise NotImplementedError("cutover is not implemented yet")


def rollback(state, old_index):
    """Switch serving back to the v1 bundle and invalidate the cache."""
    raise NotImplementedError("rollback is not implemented yet")


def migrate_and_cutover(old, queries):
    """Build v2, shadow-compare it, and cut over only on a clean report."""
    raise NotImplementedError("migrate_and_cutover is not implemented yet")

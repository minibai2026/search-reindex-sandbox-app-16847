"""Cached read facade over a built index bundle, rebuild strategy.

Reads delegate to the same clean-room rebuild module that writes
the bundle, so normalization, ranking, recommendation and cache
keys share one definition. Cache entries are keyed by the version
of the index being served, built from sorted unique normalized
terms, so a v1 answer can never be served for a v2 query.
"""
from . import rebuild


class QueryService:
    """Search and recommendation reads with a namespaced cache."""

    def __init__(self, index, cache=None):
        self.index = index
        self.cache = dict(cache or {})
        self.cache_hits = 0
        self.cache_misses = 0

    def cache_key(self, query_tokens):
        """Namespaced cache key for one query against this index."""
        return rebuild.cache_key(
            self.index.get("version", 2), query_tokens,
            self.index.get("synonyms", {}))

    def search(self, query_tokens, k=10, use_cache=True):
        """Ranked hits for one query, cached by normalized terms."""
        key = self.cache_key(query_tokens)
        if use_cache and k == 10 and key in self.cache:
            self.cache_hits += 1
            return [{"doc_id": doc_id, "score": score}
                    for doc_id, score in self.cache[key]]
        self.cache_misses += 1
        hits = rebuild.bm25_search(self.index, query_tokens, k=k)
        if use_cache and k == 10:
            self.cache[key] = [(hit["doc_id"], hit["score"])
                               for hit in hits]
        return hits

    def recommend(self, seed_doc_id, k=5):
        """Neighbour documents for one seed document."""
        return rebuild.recommend(self.index, seed_doc_id, k=k)

    def invalidate_cache(self):
        """Drop every cached answer and return how many were held."""
        held = len(self.cache)
        self.cache = {}
        return held

    def cache_report(self):
        """Cache size, namespace and hit counters for operators."""
        namespaces = sorted({key.split(":", 1)[0]
                             for key in self.cache if ":" in key})
        return {
            "entries": len(self.cache),
            "namespaces": namespaces,
            "hits": self.cache_hits,
            "misses": self.cache_misses,
            "serving_version": self.index.get("version"),
            "cache_namespace": self.index.get("cache_namespace"),
        }


def search_index(index, query_tokens, k=10):
    """Uncached BM25 search against one bundle."""
    return rebuild.bm25_search(index, query_tokens, k=k)


def recommend_docs(index, seed_doc_id, k=5):
    """Uncached recommendation read against one bundle."""
    return rebuild.recommend(index, seed_doc_id, k=k)

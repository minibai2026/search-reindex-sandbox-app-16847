"""Cached read facade over a built index bundle.

Serving reads go through one facade so cache behaviour, ranking
and recommendation stay consistent. Search results are cached
under a version-namespaced key built from normalized query terms,
which means a v1 answer can never be served for a v2 query and a
synonym surface form hits the same entry as its canonical term.
The cache stores document id lists in ranked order; scores are
recomputed on a hit only when the caller asks for them through
the ranker directly.

The facade is deliberately thin. Ranking math lives in
bm25_ranker, feature math in feature_store, and term cleanup in
tokenizer, so a change to any of those definitions flows into
serving reads without a second implementation to keep in sync.
"""
from .bm25_ranker import BM25Ranker
from .feature_store import FeatureStore
from .tokenizer import Tokenizer


class QueryService:
    """Search and recommendation reads with a namespaced cache."""

    def __init__(self, index, cache=None):
        self.index = index
        self.ranker = BM25Ranker(index)
        self.features = FeatureStore.from_index(index)
        self.tokenizer = Tokenizer(
            index.get("tokenizer", "tok-v2"), index.get("synonyms", {}))
        self.cache = dict(cache or {})
        self.cache_hits = 0
        self.cache_misses = 0

    def cache_key(self, query_tokens):
        """Namespaced cache key for one query against this index.

        Keys carry the version of the index being served, so an
        answer cached under one version can never be served for
        a query against the other.
        """
        return self.tokenizer.cache_key(
            self.index.get("version", 2), query_tokens)

    def search(self, query_tokens, k=10, use_cache=True):
        """Ranked hits for one query, cached by normalized terms."""
        key = self.cache_key(query_tokens)
        if use_cache and k == 10 and key in self.cache:
            self.cache_hits += 1
            cached = self.cache[key]
            return [{"doc_id": doc_id, "score": score}
                    for doc_id, score in cached]
        self.cache_misses += 1
        hits = self.ranker.search(query_tokens, k=k)
        if use_cache and k == 10:
            self.cache[key] = [(hit["doc_id"], hit["score"])
                               for hit in hits]
        return hits

    def recommend(self, seed_doc_id, k=5):
        """Neighbour documents for one seed document."""
        return self.features.recommend(seed_doc_id, k=k)

    def explain(self, query_tokens, doc_id):
        """Per-term ranking breakdown for one document."""
        return self.ranker.explain(query_tokens, doc_id)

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
    return BM25Ranker(index).search(query_tokens, k=k)


def recommend_docs(index, seed_doc_id, k=5):
    """Uncached recommendation read against one bundle."""
    return FeatureStore.from_index(index).recommend(seed_doc_id, k=k)

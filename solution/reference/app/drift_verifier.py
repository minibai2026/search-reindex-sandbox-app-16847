"""Shadow comparison and drift reporting before cutover.

Cutover is allowed only when the new index answers the same
recall questions as the old one. The shadow comparison replays a
query set against both bundles: the expected set is the live old
documents containing any normalized query term, mapped through
the id map, and the actual set is the full BM25 result set of
the new index. Any position where the sets differ is a mismatch
and blocks the alias move.

Beyond recall, the drift report compares corpus statistics and
ranking overlap so operators can see how much of the change is
intended, such as synonym canonicalization, and how much would
be silent ranking drift, such as statistics that still describe
the tombstoned corpus.
"""
from .bm25_ranker import BM25Ranker
from .tokenizer import Tokenizer


def _expected_sets(old, new, queries):
    """Live old result sets mapped into the new id space.

    Expected sets apply the same v2 normalization as the new
    index, because recall equivalence is defined over canonical
    terms: a synonym surface form in an old document or in the
    query must match its canonical term on both sides.
    """
    tokenizer = Tokenizer("tok-v2", new.get("synonyms", {}))
    id_map = new["id_map"]
    live_terms = [
        (id_map[str(doc["id"])], set(tokenizer.normalize(doc["tokens"])))
        for doc in old["docs"] if not doc["deleted"]
    ]
    expected = []
    for query in queries:
        terms = set(tokenizer.normalize(query))
        expected.append({new_id for new_id, doc_terms in live_terms
                         if terms & doc_terms})
    return expected


def shadow_compare(old, new, queries):
    """Compare live-document result sets before and after migration."""
    expected_sets = _expected_sets(old, new, queries)
    ranker = BM25Ranker(new)
    full_k = max(1, new["stats"]["doc_count"])
    mismatches = []
    for position, query in enumerate(queries):
        actual = {hit["doc_id"]
                  for hit in ranker.search(query, k=full_k)}
        if expected_sets[position] != actual:
            mismatches.append(position)
    return {
        "query_count": len(queries),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "ok": len(mismatches) == 0,
    }


def statistics_drift(old, new):
    """Compare stored v1 statistics with the built v2 statistics."""
    stale = old.get("stats", {})
    fresh = new.get("stats", {})
    stale_df = stale.get("df", {})
    fresh_df = fresh.get("df", {})
    changed_terms = sorted(
        term for term in set(stale_df) | set(fresh_df)
        if stale_df.get(term, 0) != fresh_df.get(term, 0))
    return {
        "stale_doc_count": stale.get("doc_count"),
        "live_doc_count": fresh.get("doc_count"),
        "stale_avgdl": stale.get("avgdl"),
        "live_avgdl": fresh.get("avgdl"),
        "terms_with_changed_df": changed_terms,
        "changed_df_count": len(changed_terms),
        "cache_namespace": new.get("cache_namespace"),
    }


def ranking_overlap(old, new, queries, k=10):
    """Mean top-k overlap between mapped old recall and new ranking.

    Recall sets are unordered, so overlap is measured against the
    expected set truncated to the same depth. The report is a
    diagnostic for operators, not a cutover gate.
    """
    if not queries:
        return {"query_count": 0, "mean_overlap": 1.0, "k": k}
    expected_sets = _expected_sets(old, new, queries)
    ranker = BM25Ranker(new)
    overlaps = []
    for position, query in enumerate(queries):
        actual = [hit["doc_id"] for hit in ranker.search(query, k=k)]
        expected = expected_sets[position]
        if not actual and not expected:
            overlaps.append(1.0)
        elif not actual or not expected:
            overlaps.append(0.0)
        else:
            hits = sum(1 for doc_id in actual if doc_id in expected)
            overlaps.append(hits / len(actual))
    return {
        "query_count": len(queries),
        "mean_overlap": sum(overlaps) / len(overlaps),
        "k": k,
    }


def recall_report(old, new, queries):
    """Combined shadow and drift summary for the cutover decision."""
    shadow = shadow_compare(old, new, queries)
    return {
        "shadow": shadow,
        "statistics": statistics_drift(old, new),
        "ranking": ranking_overlap(old, new, queries),
        "ready_for_cutover": shadow["ok"],
    }


def normalized_term_sets(old, synonyms):
    """Live old term sets under the v2 synonym graph, by old id."""
    tokenizer = Tokenizer("tok-v2", synonyms)
    result = {}
    for doc in old["docs"]:
        if doc["deleted"]:
            continue
        result[doc["id"]] = set(tokenizer.normalize(doc["tokens"]))
    return result

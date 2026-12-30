"""BM25 ranking over a built v2 bundle.

Ranking reads three things from the bundle: postings with term
frequencies, the document length column, and corpus statistics
(document count, average document length, document frequencies).
All three are v2 definitions. If any one of them still describes
the v1 corpus, scores drift even though the formula is unchanged,
which is why the migration rebuilds statistics instead of copying
them and why this ranker reads statistics from the bundle it was
handed rather than recomputing its own.

The scoring contract is fixed: k1 of 1.5, b of 0.75, inverse
document frequency log(1 + (N - df + 0.5) / (df + 0.5)), query
terms normalized and de-duplicated, only positive scores returned,
ties broken by ascending document id, and a non-positive k
returning no hits at all.
"""
import math
from collections import defaultdict

from .tokenizer import Tokenizer

K1 = 1.5
B = 0.75


class BM25Ranker:
    """BM25 scorer bound to one built index bundle."""

    def __init__(self, index, k1=K1, b=B):
        self.index = index
        self.k1 = k1
        self.b = b
        self.tokenizer = Tokenizer(
            index.get("tokenizer", "tok-v2"), index.get("synonyms", {}))

    @property
    def doc_count(self):
        return self.index["stats"]["doc_count"]

    @property
    def avgdl(self):
        return self.index["stats"]["avgdl"] or 1.0

    def idf(self, df):
        """Inverse document frequency for one term.

        The contract form adds one inside the logarithm, which
        keeps the weight positive for terms in over half the
        corpus instead of flipping their contribution negative.
        """
        doc_count = self.doc_count
        return math.log(1.0 + (doc_count - df + 0.5) / (df + 0.5))

    def term_score(self, tf, doc_length, df):
        """BM25 contribution of one term in one document."""
        denominator = tf + self.k1 * (
            1.0 - self.b + self.b * doc_length / self.avgdl)
        return self.idf(df) * (tf * (self.k1 + 1.0)) / denominator

    def search(self, query_tokens, k=10):
        """Return the top k documents for one query.

        Query terms are normalized through the bundle synonym
        graph and de-duplicated, so repeating a term in the query
        does not multiply its contribution. Only positive scores
        are returned and ties break by ascending document id.
        """
        if k <= 0 or not self.index.get("docs"):
            return []
        terms = self.tokenizer.normalize_query(query_tokens)
        lengths = self.index["doc_values"]["length"]
        scores = defaultdict(float)
        for term in terms:
            posting = self.index["postings"].get(term, [])
            df = self.index["stats"]["df"].get(term, 0)
            if not posting or df == 0:
                continue
            for doc_id, tf in posting:
                scores[doc_id] += self.term_score(tf, lengths[doc_id], df)
        ranked = sorted(((doc_id, score) for doc_id, score in scores.items()
                         if score > 0),
                        key=lambda item: (-item[1], item[0]))
        return [{"doc_id": doc_id, "score": score}
                for doc_id, score in ranked[:k]]

    def explain(self, query_tokens, doc_id):
        """Per-term score breakdown for one document and query."""
        terms = sorted(set(self.tokenizer.normalize(query_tokens)))
        lengths = self.index["doc_values"]["length"]
        rows = []
        total = 0.0
        for term in terms:
            posting = dict(
                (entry[0], entry[1])
                for entry in self.index["postings"].get(term, []))
            tf = posting.get(doc_id, 0)
            df = self.index["stats"]["df"].get(term, 0)
            contribution = 0.0
            if tf and df:
                contribution = self.term_score(tf, lengths[doc_id], df)
            total += contribution
            rows.append({
                "term": term,
                "tf": tf,
                "df": df,
                "idf": self.idf(df) if df else 0.0,
                "contribution": contribution,
            })
        return {"doc_id": doc_id, "score": total, "terms": rows}

    def matching_doc_ids(self, query_tokens):
        """Every document containing any normalized query term."""
        terms = set(self.tokenizer.normalize(query_tokens))
        matched = set()
        for term in terms:
            for doc_id, _tf in self.index["postings"].get(term, []):
                matched.add(doc_id)
        return matched


def search_index(index, query_tokens, k=10):
    """Convenience wrapper around BM25Ranker.search."""
    return BM25Ranker(index).search(query_tokens, k=k)

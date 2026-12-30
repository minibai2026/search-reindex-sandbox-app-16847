"""Recommendation feature rows and cosine ranking.

Feature rows travel with the documents during migration. A row
that belonged to old id 90 must be readable under the new id the
document received, and rows are stored L2-normalized so cosine
similarity at read time is a plain dot product over unit vectors.
Both halves matter: a correct row under the wrong id recommends
neighbours of a different document, and an unnormalized row makes
popularity of scale look like similarity of direction.

The store also answers recommendation reads directly from a built
bundle, including bundles whose rows were stored unnormalized by
another writer, so the cosine computation itself divides by the
row norms instead of assuming the storage invariant held.
"""
import math


def vector_norm(vector):
    """Euclidean length of one feature row."""
    return math.sqrt(sum(value * value for value in vector))


def normalize_vector(vector):
    """Scale one feature row to unit length for storage.

    Rows are divided by their Euclidean length so stored rows
    are unit vectors and direction is the only signal left. A
    zero row stays zero rather than raising.
    """
    row = [float(value) for value in vector]
    norm = vector_norm(row)
    if norm > 0:
        vector = [x / norm for x in row]
        return vector
    return row


def cosine(left, right):
    """Cosine similarity between two feature rows.

    Norms are divided out explicitly so rows stored unnormalized
    by another writer still rank by direction, and a zero row
    scores zero against everything instead of raising.
    """
    seed_norm = vector_norm(left)
    norm = vector_norm(right)
    if seed_norm == 0 or norm == 0:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    return dot / (seed_norm * norm)


class FeatureStore:
    """Feature rows of one built bundle, keyed by new document id."""

    def __init__(self, features):
        self._features = {
            int(doc_id): [float(value) for value in row]
            for doc_id, row in dict(features).items()
        }

    @classmethod
    def from_index(cls, index):
        return cls(index.get("features", {}))

    def doc_ids(self):
        """Sorted document ids that carry a feature row."""
        return sorted(self._features)

    def row(self, doc_id):
        """Return one feature row or raise ValueError."""
        if doc_id not in self._features:
            raise ValueError("unknown seed document")
        return list(self._features[doc_id])

    def dimension(self):
        """Common row width, or 0 when the store is empty."""
        widths = {len(row) for row in self._features.values()}
        if len(widths) == 1:
            return widths.pop()
        return 0

    def recommend(self, seed_doc_id, k=5):
        """Rank other documents by cosine similarity to the seed.

        The seed never recommends itself, ties break by ascending
        document id, and a non-positive k returns no hits.
        """
        if seed_doc_id not in self._features:
            raise ValueError("unknown seed document")
        if k <= 0:
            return []
        seed = self._features[seed_doc_id]
        scored = []
        for doc_id in self._features:
            if doc_id == seed_doc_id:
                continue
            score = cosine(seed, self._features[doc_id])
            scored.append((doc_id, score))
        scored.sort(key=lambda item: (-item[1], item[0]))
        return [{"doc_id": doc_id, "score": score}
                for doc_id, score in scored[:k]]

    def nearest(self, vector, k=5, exclude=None):
        """Rank rows against an ad hoc query vector."""
        scored = []
        for doc_id, row in self._features.items():
            if exclude is not None and doc_id == exclude:
                continue
            scored.append((doc_id, cosine(vector, row)))
        scored.sort(key=lambda item: (-item[1], item[0]))
        return [{"doc_id": doc_id, "score": score}
                for doc_id, score in scored[:max(0, k)]]

    def alignment_report(self, doc_count):
        """Check that rows align with a contiguous id space."""
        expected = list(range(doc_count))
        present = self.doc_ids()
        return {
            "doc_count": doc_count,
            "rows": len(present),
            "missing": [doc_id for doc_id in expected
                        if doc_id not in self._features],
            "unexpected": [doc_id for doc_id in present
                           if doc_id not in set(expected)],
            "dimension": self.dimension(),
            "ok": present == expected,
        }

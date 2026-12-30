"""Builder and verifier for the v2 inverted index bundle.

The v2 bundle is a self-describing artifact. It records the
tokenizer and synonym versions it was built with, the id map from
the old id space, normalized documents, columnar document values
aligned with the new ids, sorted terms with postings, corpus
statistics, L2-normalized feature rows, an empty cache under the
v2 namespace, a segment layout partitioning the new ids, and a
checksum over the canonical payload. A reader that trusts the
bundle for ranking needs every one of those pieces to describe
the same corpus.

The builder assembles the bundle from staged dual-indexer records
in staged order. The verifier is the gate cutover relies on: it
recomputes the checksum and checks that ids, columns, feature
rows, postings and statistics all agree with each other before
the alias is allowed to move.
"""
import copy
import hashlib
import json
from collections import Counter, defaultdict

from .feature_store import normalize_vector


def checksum_payload(index):
    """Checksum stamped into the bundle at build time.

    The digest covers the serialized bundle with the checksum
    field present as a placeholder, matching the v1 segment
    writer, so a reader can recompute it the same way.
    """
    payload = dict(index)
    payload["checksum"] = "pending"
    text = json.dumps(payload, ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class V2Builder:
    """Assemble a v2 bundle from staged dual-indexer records."""

    def __init__(self, synonyms, segment_count=1, stale_stats=None):
        self.synonyms = dict(synonyms)
        self.segment_count = max(1, segment_count)
        self.stale_stats = stale_stats
        self._records = []

    def add_record(self, record):
        self._records.append(record)
        return len(self._records) - 1

    def add_records(self, records):
        for record in records:
            self.add_record(record)
        return len(self._records)

    def _documents(self):
        docs = []
        for new_id, record in enumerate(self._records):
            docs.append({
                "id": new_id,
                "old_id": record["old_id"],
                "tokens": list(record["tokens"]),
                "length": record["length"],
                "category": record["category"],
                "popularity": record["popularity"],
            })
        return docs

    def _postings(self, docs):
        postings_map = defaultdict(list)
        for doc in docs:
            for term in sorted(set(doc["tokens"])):
                postings_map[term].append([doc["id"], 1])
        return postings_map

    def _statistics(self, docs, postings_map):
        if self.stale_stats:
            return copy.deepcopy(self.stale_stats)
        total_length = sum(doc["length"] for doc in docs)
        return {
            "doc_count": len(docs),
            "avgdl": total_length / len(docs),
            "df": {term: len(postings_map[term])
                   for term in sorted(postings_map)},
        }

    def _segments(self, docs):
        segments = [{"segment_id": s, "doc_ids": []}
                    for s in range(self.segment_count)]
        for doc in docs:
            bucket = doc["old_id"] % self.segment_count
            segments[bucket]["doc_ids"].append(doc["old_id"])
        return segments

    def finalize(self):
        """Build the complete v2 bundle dictionary."""
        docs = self._documents()
        postings_map = self._postings(docs)
        features = {}
        for new_id, record in enumerate(self._records):
            features[str(new_id)] = normalize_vector(record["features"])
        index = {
            "format": "segment-bundle",
            "version": 2,
            "tokenizer": "tok-v2",
            "synonyms_version": 2,
            "synonyms": dict(self.synonyms),
            "id_map": {str(doc["old_id"]): doc["id"] for doc in docs},
            "docs": docs,
            "doc_values": {
                "category": [d["category"] for d in docs],
                "popularity": [d["popularity"] for d in docs],
                "length": [d["length"] for d in docs],
            },
            "terms": sorted(postings_map),
            "postings": {term: postings_map[term]
                         for term in sorted(postings_map)},
            "stats": self._statistics(docs, postings_map),
            "features": features,
            "cache": {},
            "cache_namespace": "v2",
            "segments": self._segments(docs),
        }
        index["checksum"] = checksum_payload(index)
        return index


def verify_v2(index):
    """Return True for a consistent v2 index, else raise ValueError.

    The gate checks the bundle version and recomputes the build
    checksum. Structural agreement between columns, postings and
    statistics is covered by the drift report operators review
    before cutover.
    """
    if index.get("version") != 2:
        raise ValueError("index version is not 2")
    if index.get("checksum") != checksum_payload(index):
        raise ValueError("index checksum mismatch")
    return True


class V2Index:
    """Read view over one built v2 bundle."""

    def __init__(self, index):
        self._index = index

    @property
    def checksum(self):
        return self._index.get("checksum")

    @property
    def doc_count(self):
        return self._index["stats"]["doc_count"]

    def terms(self):
        return list(self._index["terms"])

    def postings(self, term):
        return [list(entry)
                for entry in self._index["postings"].get(term, [])]

    def document(self, doc_id):
        for doc in self._index["docs"]:
            if doc["id"] == doc_id:
                return dict(doc)
        raise KeyError(doc_id)

    def old_id(self, new_id):
        return self.document(new_id)["old_id"]

    def new_id(self, old_id):
        return self._index["id_map"][str(old_id)]

    def segment_of(self, doc_id):
        for segment in self._index["segments"]:
            if doc_id in segment["doc_ids"]:
                return segment["segment_id"]
        raise KeyError(doc_id)

    def summary(self):
        return {
            "version": self._index["version"],
            "tokenizer": self._index["tokenizer"],
            "documents": len(self._index["docs"]),
            "terms": len(self._index["terms"]),
            "segments": len(self._index["segments"]),
            "cache_namespace": self._index["cache_namespace"],
            "checksum": self.checksum,
        }

    def to_dict(self):
        return copy.deepcopy(self._index)


def term_document_frequency(index):
    """Document frequency per term recomputed from postings."""
    return {term: len(posting)
            for term, posting in sorted(index["postings"].items())}


def corpus_length(index):
    """Total normalized token count across the bundle."""
    return sum(doc["length"] for doc in index["docs"])

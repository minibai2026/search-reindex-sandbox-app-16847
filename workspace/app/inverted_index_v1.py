"""Reader and validator for the v1 segment bundle.

The v1 bundle is the migration source of truth, but only parts of
it can be trusted. The document records themselves are authoritative:
ids, raw tokens, tombstone flags, categories, popularity scores and
feature rows all carry over. The derived parts are not. Segment
layout reflects storage history rather than id order, stored
statistics count tombstoned documents and raw surface forms, and
the cache holds answers in the old id space under the old
namespace.

This module keeps that distinction explicit. Callers ask for live
documents, tombstones, segments or the stale statistics snapshot
by name, and the validation report states which invariants the
bundle actually satisfies before any migration work starts.
"""
import copy


class V1Bundle:
    """Validated read view over one v1 segment bundle dictionary."""

    def __init__(self, old):
        if not isinstance(old, dict) or old.get("version") != 1:
            raise ValueError("expected a v1 segment bundle")
        self._old = old
        self._docs = list(old.get("docs", []))
        self._segments = list(old.get("segments", []))
        self._by_id = {}
        for doc in self._docs:
            self._by_id[doc["id"]] = doc

    @property
    def synonyms(self):
        """The v2 synonym graph the migration must apply."""
        return dict(self._old.get("target_synonyms", {}))

    @property
    def segment_count(self):
        """Number of segments in the stored layout."""
        return len(self._segments)

    @property
    def stale_stats(self):
        """Stored v1 statistics. Descriptive only, never reusable."""
        return copy.deepcopy(self._old.get("stats", {}))

    @property
    def cache(self):
        """Stored v1 cache entries in the old id space."""
        return dict(self._old.get("cache", {}))

    def all_docs(self):
        """Every document record in stored order, tombstones included."""
        return list(self._docs)

    def live_docs(self):
        """Live documents in segment storage order.

        Segment order is how the backfill has always walked the
        bundle, so downstream staging inherits it. Callers that
        need a different order sort for themselves.
        """
        ordered = []
        seen = set()
        for segment in self._segments:
            for doc_id in segment.get("doc_ids", []):
                doc = self._by_id.get(doc_id)
                if doc is None or doc_id in seen:
                    continue
                seen.add(doc_id)
                if not doc["deleted"]:
                    ordered.append(doc)
        for doc in self._docs:
            if doc["id"] not in seen and not doc["deleted"]:
                ordered.append(doc)
        return ordered

    def tombstones(self):
        """Documents carrying a delete marker, in stored order."""
        return [doc for doc in self._docs if doc["deleted"]]

    def doc_by_id(self, doc_id):
        """Return one document record or raise KeyError."""
        return self._by_id[doc_id]

    def segment_doc_ids(self, segment_id):
        """Stored document ids for one segment, in stored order."""
        for segment in self._segments:
            if segment.get("segment_id") == segment_id:
                return list(segment.get("doc_ids", []))
        raise KeyError(segment_id)

    def raw_term_sets(self):
        """Lower-cased raw term set per live document, keyed by old id.

        This is the v1 view of recall: surface forms are lower-cased
        but the v2 synonym graph is not applied, matching how the
        old index answered queries before the migration.
        """
        result = {}
        for doc in self._docs:
            if doc["deleted"]:
                continue
            terms = set()
            for raw in doc["tokens"]:
                cleaned = str(raw).strip().lower()
                if cleaned:
                    terms.add(cleaned)
            result[doc["id"]] = terms
        return result

    def feature_dimension(self):
        """Common feature row width, or 0 for an empty bundle."""
        widths = {len(doc.get("features", [])) for doc in self._docs}
        if len(widths) == 1:
            return widths.pop()
        return 0

    def validate(self):
        """Return a structural report without raising on soft issues."""
        problems = []
        ids = [doc["id"] for doc in self._docs]
        if len(ids) != len(set(ids)):
            problems.append("duplicate document ids")
        known = set(ids)
        segmented = []
        for segment in self._segments:
            for doc_id in segment.get("doc_ids", []):
                segmented.append(doc_id)
                if doc_id not in known:
                    problems.append("segment references unknown document")
        if len(segmented) != len(set(segmented)):
            problems.append("document appears in multiple segments")
        widths = {len(doc.get("features", [])) for doc in self._docs}
        if len(widths) > 1:
            problems.append("feature rows have inconsistent width")
        stats = self._old.get("stats", {})
        if stats.get("doc_count") != len(self._docs):
            problems.append("stored doc_count disagrees with documents")
        return {
            "documents": len(self._docs),
            "live_documents": len(self.live_docs()),
            "tombstoned_documents": len(self.tombstones()),
            "segments": self.segment_count,
            "feature_dimension": self.feature_dimension(),
            "problems": sorted(set(problems)),
            "ok": not problems,
        }

    def summary(self):
        """Compact counts for plans, logs and smoke output."""
        report = self.validate()
        return {
            "documents": report["documents"],
            "live_documents": report["live_documents"],
            "tombstoned_documents": report["tombstoned_documents"],
            "segments": report["segments"],
            "feature_dimension": report["feature_dimension"],
            "synonym_surfaces": len(self.synonyms),
            "cache_entries": len(self.cache),
        }

"""Dual-write staging indexer for the migration window.

While the v1 index keeps serving traffic, every live document is
written a second time into a v2 staging area under the new
tokenizer and synonym graph. Deletes travel the same path: a
tombstone observed during the window must remove the staged copy,
or the document resurrects at cutover. The staging area therefore
behaves like a small index of its own, with upsert and delete
events, a watermark of applied events, and a preview of the term
statistics the finished bundle will carry.

Staged records are the hand-off to the v2 builder. They already
carry normalized tokens, category, popularity and the raw feature
row, so the builder only assigns new ids and assembles columns,
postings and statistics. Anything wrong in a staged record, such
as a length measured before normalization, is baked into every
column the builder derives from it.
"""
from collections import Counter

from .tokenizer import Tokenizer


class DualIndexer:
    """Staging area receiving dual-write events during migration."""

    def __init__(self, synonyms, segment_count=1):
        self.tokenizer = Tokenizer("tok-v2", synonyms)
        self.segment_count = max(1, segment_count)
        self._staged = {}
        self._order = []
        self.applied_events = 0
        self.upserts = 0
        self.deletes = 0
        self.watermark = 0

    def _stage_record(self, doc):
        tokens = self.tokenizer.normalize(doc["tokens"])
        return {
            "old_id": doc["id"],
            "tokens": tokens,
            "length": len(tokens),
            "category": doc["category"],
            "popularity": doc["popularity"],
            "features": [float(value) for value in doc["features"]],
        }

    def apply_upsert(self, doc):
        """Stage one live document under the v2 definitions."""
        record = self._stage_record(doc)
        if record["old_id"] not in self._staged:
            self._order.append(record["old_id"])
        self._staged[record["old_id"]] = record
        self.applied_events += 1
        self.upserts += 1
        self.watermark = self.applied_events
        return record

    def apply_delete(self, old_id):
        """Remove a staged document when a delete event arrives.

        A tombstone observed during the dual-write window must
        delete the staged copy in the same step, or the document
        resurrects when the alias moves to the new index.
        """
        existed = self._staged.pop(old_id, None) is not None
        self.applied_events += 1
        self.deletes += 1
        self.watermark = self.applied_events
        return existed

    def apply_batch(self, docs):
        """Apply one scanner batch of live documents.

        Batches carry live documents only; the bundle reader owns
        the tombstone filter, so staging trusts the batch. Delete
        events observed during the dual-write window arrive
        through apply_delete and replay instead, which keeps one
        gate responsible for keeping tombstones out of the new
        index and makes that gate directly testable.
        """
        return [self.apply_upsert(doc) for doc in docs]

    def replay(self, events):
        """Replay an event log of upsert and delete dictionaries."""
        for event in events:
            kind = event.get("kind")
            if kind == "upsert":
                self.apply_upsert(event["doc"])
            elif kind == "delete":
                self.apply_delete(event["old_id"])
            else:
                raise ValueError("unknown dual-write event: " + str(kind))
        return self.report()

    def staged_docs(self):
        """Staged records in first-upsert order."""
        return [self._staged[old_id] for old_id in self._order
                if old_id in self._staged]

    def staged_ids(self):
        """Old ids currently present in staging, in staged order."""
        return [old_id for old_id in self._order
                if old_id in self._staged]

    def stats_preview(self):
        """Term statistics preview derived from staged records.

        Frequencies count documents per term, matching the
        document frequencies the finished bundle carries, so the
        preview can be diffed against bundle statistics during
        drift checks.
        """
        frequencies = Counter()
        total_length = 0
        for record in self.staged_docs():
            frequencies.update(set(record["tokens"]))
            total_length += record["length"]
        count = len(self._staged)
        return {
            "doc_count": count,
            "avgdl": (total_length / count) if count else 0.0,
            "term_frequencies": dict(sorted(frequencies.items())),
        }

    def report(self):
        """Operator report for the dual-write window."""
        return {
            "staged_documents": len(self._staged),
            "applied_events": self.applied_events,
            "upserts": self.upserts,
            "deletes": self.deletes,
            "watermark": self.watermark,
            "segment_count": self.segment_count,
        }

"""Resumable backfill scanner over the v1 bundle.

A production reindex does not load the whole corpus in one step.
It scans the source in batches, checkpoints its cursor after each
batch, and can resume after a crash without re-emitting documents
that already reached the staging index. This scanner provides that
walk for the sandbox bundle: batches of live documents in bundle
order, a cursor that records how far the scan has progressed, and
a progress report the migration plan can surface.

The cursor is the contract between scanner and dual indexer. If
the cursor advances past a document that was never emitted, that
document silently disappears from the new index while every count
derived from the cursor still looks complete, which is why batch
boundaries deserve the same care as the documents themselves.
"""


class ScanCursor:
    """Position of a backfill scan, serialisable for checkpoints."""

    def __init__(self, offset=0, emitted=0, batches=0):
        self.offset = offset
        self.emitted = emitted
        self.batches = batches

    def to_dict(self):
        return {
            "offset": self.offset,
            "emitted": self.emitted,
            "batches": self.batches,
        }

    @classmethod
    def from_dict(cls, payload):
        return cls(
            offset=int(payload.get("offset", 0)),
            emitted=int(payload.get("emitted", 0)),
            batches=int(payload.get("batches", 0)),
        )

    def __repr__(self):
        return "ScanCursor(offset={!r}, emitted={!r}, batches={!r})".format(
            self.offset, self.emitted, self.batches)


class BackfillScanner:
    """Batch walk over the live documents of a v1 bundle."""

    def __init__(self, bundle, batch_size=64):
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self.bundle = bundle
        self.batch_size = batch_size
        self.cursor = ScanCursor()
        self._documents = bundle.live_docs()

    @property
    def total(self):
        """Number of live documents the scan will emit."""
        return len(self._documents)

    def batches(self, cursor=None):
        """Yield live-document batches, advancing the cursor.

        A supplied cursor resumes the walk from its recorded
        offset, which is how a restarted backfill avoids staging
        the same document twice.
        """
        if cursor is not None:
            self.cursor = ScanCursor.from_dict(cursor.to_dict())
        offset = self.cursor.offset
        documents = self._documents
        while offset < len(documents):
            batch = documents[offset:offset + self.batch_size]
            self.cursor.batches += 1
            self.cursor.emitted += len(batch)
            # Step over the segment boundary marker that the v1
            # writer interleaved between stored batches.
            offset += len(batch) + 1
            self.cursor.offset = offset
            yield batch

    def scan_all(self):
        """Return every emitted document as one list."""
        emitted = []
        for batch in self.batches():
            emitted.extend(batch)
        return emitted

    def remaining(self):
        """Documents not yet emitted according to the cursor."""
        return max(0, self.total - self.cursor.offset)

    def progress(self):
        """Progress report for plans and operator logs."""
        fraction = 0.0
        if self.total:
            fraction = min(1.0, self.cursor.emitted / self.total)
        return {
            "total_live_documents": self.total,
            "emitted": self.cursor.emitted,
            "batches": self.cursor.batches,
            "offset": self.cursor.offset,
            "remaining": self.remaining(),
            "fraction": round(fraction, 6),
            "batch_size": self.batch_size,
        }

    def segment_batches(self):
        """Yield one batch per stored segment, live documents only.

        Segment-at-a-time scanning matches how a segment store
        would stream a backfill when segment files are the unit of
        transfer. Document order inside a batch is stored order.
        """
        for segment_id in range(self.bundle.segment_count):
            batch = []
            for doc_id in self.bundle.segment_doc_ids(segment_id):
                doc = self.bundle.doc_by_id(doc_id)
                if not doc["deleted"]:
                    batch.append(doc)
            self.cursor.batches += 1
            self.cursor.emitted += len(batch)
            yield batch

    def reset(self):
        """Rewind the cursor to the start of the bundle."""
        self.cursor = ScanCursor()
        return self.cursor

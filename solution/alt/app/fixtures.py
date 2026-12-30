"""Deterministic synthetic old-format index builder.

All documents, queries and feature vectors are generated locally
from a fixed seed. No production data, personal data or credentials
are used, and no external service is contacted. The bundle mirrors
the shape a real segment store would hand to a migration job:

1. Documents carry non-contiguous ids, raw tokens that may include
   upper-case and synonym surface forms, a tombstone flag, a
   category, a popularity score and a recommendation feature row.
2. Segments partition the document list in storage order, which is
   not id order once tombstones and updates have accumulated.
3. Stored statistics deliberately count tombstoned documents and
   raw tokens, so they describe the old corpus, not the live one.
4. The query cache is keyed under the v1 namespace and holds result
   lists in the old id space.

A correct migration therefore cannot reuse the stored statistics,
the segment layout, the cache or the raw token stream. It has to
rebuild each of those under the v2 definitions together.
"""
import random
from collections import Counter

SYNONYMS_V2 = {
    "autos": "car",
    "automobile": "car",
    "phones": "phone",
    "mobiles": "phone",
    "bikes": "bicycle",
    "laptops": "notebook",
    "movies": "film",
    "songs": "track",
}

VOCAB = [
    "car", "autos", "automobile", "phone", "phones", "mobiles",
    "bicycle", "bikes", "notebook", "laptops", "film", "movies",
    "track", "songs", "search", "index", "segment", "ranking",
    "query", "cache", "vector", "recall", "feature", "token",
    "document", "cluster", "shard", "merge", "signal", "click",
    "session", "catalog", "price", "review", "seller", "delivery",
    "warranty", "battery", "screen", "camera", "keyboard",
    "road", "city", "travel", "music", "video", "photo", "garden",
    "kitchen", "office", "sport", "winter", "summer",
]

CATEGORIES = ["vehicles", "devices", "media", "home", "sport", "office"]

CATEGORY_POPULARITY = {
    "vehicles": 0.72,
    "devices": 0.81,
    "media": 0.64,
    "home": 0.43,
    "sport": 0.51,
    "office": 0.38,
}

FEATURE_DIM = 6
FIRST_DOC_ID = 5000
DOC_ID_STRIDE = 3
TOMBSTONE_PERIOD = 17


def _document_tokens(rng, length):
    """Draw one raw token stream with surface-form noise mixed in."""
    tokens = []
    for _ in range(length):
        term = rng.choice(VOCAB)
        roll = rng.random()
        if roll < 0.08:
            term = term.upper()
        elif roll < 0.12:
            term = " " + term + " "
        tokens.append(term)
    return tokens


def _feature_row(rng, category):
    """Draw one recommendation feature row biased by category."""
    base = CATEGORY_POPULARITY[category]
    row = []
    for axis in range(FEATURE_DIM):
        centre = base - 0.5 if axis == 0 else 0.0
        row.append(round(rng.uniform(-1.0, 1.0) + centre, 6))
    return row


def _stale_statistics(docs):
    """Statistics as the v1 writer stored them, tombstones included.

    Document frequencies use raw lower-cased tokens without the v2
    synonym mapping, the document count includes tombstones, and
    the average length uses raw token counts. Every one of those
    choices is wrong for the v2 corpus, which is the point: the
    migration must recompute statistics from live documents only.
    """
    stale_df = Counter()
    for doc in docs:
        for term in {raw.strip().lower() for raw in doc["tokens"]}:
            if term:
                stale_df[term] += 1
    total_length = sum(len(doc["tokens"]) for doc in docs)
    return {
        "doc_count": len(docs),
        "avgdl": (total_length / len(docs)) if docs else 0.0,
        "df": dict(sorted(stale_df.items())),
    }


def _segment_layout(docs, segment_count):
    """Partition documents into segments in storage order."""
    segments = []
    per_segment = 0
    if docs and segment_count > 0:
        per_segment = (len(docs) + segment_count - 1) // segment_count
    for segment_id in range(segment_count):
        chunk = []
        if per_segment:
            start = segment_id * per_segment
            chunk = docs[start:start + per_segment]
        segments.append({
            "segment_id": segment_id,
            "doc_ids": [doc["id"] for doc in chunk],
        })
    return segments


def make_old_index(doc_count=480, seed=20261229, segment_count=8):
    """Return a v1 segment bundle with tombstones and stale stats."""
    rng = random.Random(seed)
    docs = []
    for position in range(doc_count):
        category = CATEGORIES[position % len(CATEGORIES)]
        docs.append({
            "id": FIRST_DOC_ID + position * DOC_ID_STRIDE,
            "tokens": _document_tokens(rng, rng.randint(8, 20)),
            "deleted": (position % TOMBSTONE_PERIOD
                        == TOMBSTONE_PERIOD - 1),
            "category": category,
            "popularity": round(
                min(1.0, max(0.0, CATEGORY_POPULARITY[category]
                             + rng.uniform(-0.3, 0.3))), 6),
            "features": _feature_row(rng, category),
        })
    return {
        "format": "segment-bundle",
        "version": 1,
        "tokenizer": "tok-v1",
        "synonyms_version": 1,
        "target_synonyms": dict(SYNONYMS_V2),
        "docs": docs,
        "segments": _segment_layout(docs, segment_count),
        "stats": _stale_statistics(docs),
        "cache": {"v1:car": [5000, 5003], "v1:phone": [5006]},
        "alias": {"name": "search", "serving_version": 1},
    }


def make_queries(count=120, seed=977):
    """Deterministic replay queries, including synonym surface forms."""
    rng = random.Random(seed)
    queries = []
    for _ in range(count):
        width = rng.randint(1, 3)
        query = [rng.choice(VOCAB) for _ in range(width)]
        if rng.random() < 0.15 and query:
            query[0] = query[0].upper()
        queries.append(query)
    return queries


def make_empty_index():
    """A v1 bundle with no documents at all."""
    return {
        "format": "segment-bundle",
        "version": 1,
        "tokenizer": "tok-v1",
        "synonyms_version": 1,
        "target_synonyms": dict(SYNONYMS_V2),
        "docs": [],
        "segments": [{"segment_id": 0, "doc_ids": []}],
        "stats": {"doc_count": 0, "avgdl": 0.0, "df": {}},
        "cache": {"v1:car": [5000]},
        "alias": {"name": "search", "serving_version": 1},
    }

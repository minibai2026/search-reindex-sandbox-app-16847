"""Deterministic synthetic old-format index builder.

All documents, queries and feature vectors are generated locally from a
fixed seed. No production data, personal data or credentials are used.
"""
import random
from collections import Counter

SYNONYMS_V2 = {
    "autos": "car", "automobile": "car", "phones": "phone",
    "mobiles": "phone", "bikes": "bicycle", "laptops": "notebook",
    "movies": "film", "songs": "track",
}
VOCAB = [
    "car", "autos", "automobile", "phone", "phones", "mobiles", "bicycle",
    "bikes", "notebook", "laptops", "film", "movies", "track", "songs",
    "search", "index", "segment", "ranking", "query", "cache", "vector",
    "recall", "feature", "token", "document", "cluster", "shard", "merge",
    "signal", "click", "session", "catalog", "price", "review", "seller",
    "delivery", "warranty", "battery", "screen", "camera", "keyboard",
]
CATEGORIES = ["vehicles", "devices", "media", "home", "sport", "office"]


def make_old_index(doc_count=480, seed=20261229, segment_count=8):
    """Return a v1 segment bundle with tombstones and stale statistics."""
    rng = random.Random(seed)
    docs = []
    for i in range(doc_count):
        length = rng.randint(8, 20)
        tokens = []
        for _ in range(length):
            token = rng.choice(VOCAB)
            if rng.random() < 0.08:
                token = token.upper()
            tokens.append(token)
        docs.append({
            "id": 5000 + i * 3,
            "tokens": tokens,
            "deleted": (i % 17 == 16),
            "category": CATEGORIES[i % len(CATEGORIES)],
            "popularity": round(rng.random(), 6),
            "features": [round(rng.uniform(-1.0, 1.0), 6) for _ in range(6)],
        })
    # Stale v1 statistics deliberately include tombstoned documents and
    # use raw lower-cased tokens without the v2 synonym mapping.
    stale_df = Counter()
    for doc in docs:
        for token in {t.lower() for t in doc["tokens"]}:
            stale_df[token] += 1
    segments = []
    per = (len(docs) + segment_count - 1) // segment_count if docs else 0
    for s in range(segment_count):
        chunk = docs[s * per:(s + 1) * per] if per else []
        segments.append({"segment_id": s, "doc_ids": [d["id"] for d in chunk]})
    return {
        "format": "segment-bundle",
        "version": 1,
        "tokenizer": "tok-v1",
        "synonyms_version": 1,
        "target_synonyms": dict(SYNONYMS_V2),
        "docs": docs,
        "segments": segments,
        "stats": {
            "doc_count": len(docs),
            "avgdl": (sum(len(d["tokens"]) for d in docs) / len(docs)) if docs else 0.0,
            "df": dict(sorted(stale_df.items())),
        },
        "cache": {"v1:car": [5000, 5003], "v1:phone": [5006]},
    }


def make_queries(count=120, seed=977):
    """Deterministic replay queries, including synonym surface forms."""
    rng = random.Random(seed)
    return [[rng.choice(VOCAB) for _ in range(rng.randint(1, 3))]
            for _ in range(count)]

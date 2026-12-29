"""Reference migration from the v1 segment bundle to the v2 layout.

Runbook summary: inventory live documents, remap ids contiguously in
old-id order, normalize tokens under the v2 synonym graph, rebuild
postings and BM25 statistics from live documents only, remap and
L2-normalize recommendation features, drop every v1 cache entry, and
stamp a checksum over the canonical v2 payload. Cutover is allowed
only after shadow comparison reports no result-set mismatch.
"""
import hashlib
import json
import math
from collections import Counter, defaultdict

K1 = 1.5
B = 0.75


def normalize_tokens(tokens, synonyms):
    out = []
    for token in tokens:
        cleaned = str(token).strip().lower()
        if not cleaned:
            continue
        out.append(synonyms.get(cleaned, cleaned))
    return out


def _checksum(index):
    payload = {k: v for k, v in index.items() if k != "checksum"}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_v2(old):
    if old.get("version") != 1:
        raise ValueError("expected a v1 segment bundle")
    synonyms = dict(old.get("target_synonyms", {}))
    live = sorted((d for d in old["docs"] if not d["deleted"]),
                  key=lambda d: d["id"])
    id_map = {str(doc["id"]): new_id for new_id, doc in enumerate(live)}
    docs = []
    postings_map = defaultdict(list)
    df = Counter()
    total_length = 0
    for new_id, doc in enumerate(live):
        tokens = normalize_tokens(doc["tokens"], synonyms)
        counts = Counter(tokens)
        for term in sorted(counts):
            postings_map[term].append([new_id, counts[term]])
            df[term] += 1
        total_length += len(tokens)
        docs.append({
            "id": new_id,
            "old_id": doc["id"],
            "tokens": tokens,
            "length": len(tokens),
            "category": doc["category"],
            "popularity": doc["popularity"],
        })
    features = {}
    for new_id, doc in enumerate(live):
        vector = [float(x) for x in doc["features"]]
        norm = math.sqrt(sum(x * x for x in vector))
        if norm > 0:
            vector = [x / norm for x in vector]
        features[str(new_id)] = vector
    segment_count = max(1, len(old.get("segments", [])) or 1)
    segments = [{"segment_id": s, "doc_ids": []} for s in range(segment_count)]
    for doc in docs:
        segments[doc["id"] % segment_count]["doc_ids"].append(doc["id"])
    index = {
        "format": "segment-bundle",
        "version": 2,
        "tokenizer": "tok-v2",
        "synonyms_version": 2,
        "synonyms": synonyms,
        "id_map": id_map,
        "docs": docs,
        "doc_values": {
            "category": [d["category"] for d in docs],
            "popularity": [d["popularity"] for d in docs],
            "length": [d["length"] for d in docs],
        },
        "terms": sorted(postings_map),
        "postings": {t: postings_map[t] for t in sorted(postings_map)},
        "stats": {
            "doc_count": len(docs),
            "avgdl": (total_length / len(docs)) if docs else 0.0,
            "df": {t: df[t] for t in sorted(df)},
        },
        "features": features,
        "cache": {},
        "cache_namespace": "v2",
        "segments": segments,
    }
    index["checksum"] = _checksum(index)
    return index


def verify_v2(index):
    if index.get("version") != 2:
        raise ValueError("index version is not 2")
    if index.get("checksum") != _checksum(index):
        raise ValueError("index checksum mismatch")
    docs = index["docs"]
    if [d["id"] for d in docs] != list(range(len(docs))):
        raise ValueError("document ids are not contiguous")
    for column in ("category", "popularity", "length"):
        if len(index["doc_values"][column]) != len(docs):
            raise ValueError("doc_values column is misaligned: " + column)
    if sorted(index["features"], key=int) != [str(d["id"]) for d in docs]:
        raise ValueError("feature rows do not align with documents")
    expected_df = {}
    for term, posting in index["postings"].items():
        ids = [entry[0] for entry in posting]
        if ids != sorted(ids):
            raise ValueError("posting list is not sorted: " + term)
        expected_df[term] = len(posting)
    if index["stats"]["df"] != expected_df:
        raise ValueError("document frequencies disagree with postings")
    if index["stats"]["doc_count"] != len(docs):
        raise ValueError("doc_count disagrees with documents")
    return True


def bm25_search(index, query_tokens, k=10):
    if k <= 0 or not index["docs"]:
        return []
    terms = sorted(set(normalize_tokens(query_tokens, index.get("synonyms", {}))))
    doc_count = index["stats"]["doc_count"]
    avgdl = index["stats"]["avgdl"] or 1.0
    lengths = index["doc_values"]["length"]
    scores = defaultdict(float)
    for term in terms:
        posting = index["postings"].get(term, [])
        df = index["stats"]["df"].get(term, 0)
        if not posting or df == 0:
            continue
        idf = math.log(1.0 + (doc_count - df + 0.5) / (df + 0.5))
        for doc_id, tf in posting:
            denom = tf + K1 * (1.0 - B + B * lengths[doc_id] / avgdl)
            scores[doc_id] += idf * (tf * (K1 + 1.0)) / denom
    ranked = sorted(((doc_id, score) for doc_id, score in scores.items()
                     if score > 0),
                    key=lambda item: (-item[1], item[0]))
    return [{"doc_id": doc_id, "score": score} for doc_id, score in ranked[:k]]


def recommend(index, seed_doc_id, k=5):
    features = index["features"]
    if str(seed_doc_id) not in features:
        raise ValueError("unknown seed document")
    if k <= 0:
        return []
    seed = features[str(seed_doc_id)]
    seed_norm = math.sqrt(sum(x * x for x in seed)) or 1.0
    scored = []
    for key, vector in features.items():
        doc_id = int(key)
        if doc_id == seed_doc_id:
            continue
        norm = math.sqrt(sum(x * x for x in vector)) or 1.0
        dot = sum(a * b for a, b in zip(seed, vector))
        scored.append((doc_id, dot / (seed_norm * norm)))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return [{"doc_id": doc_id, "score": score} for doc_id, score in scored[:k]]


def shadow_compare(old, new, queries):
    synonyms = new.get("synonyms", {})
    id_map = new["id_map"]
    live_terms = [(id_map[str(doc["id"])],
                   set(normalize_tokens(doc["tokens"], synonyms)))
                  for doc in old["docs"] if not doc["deleted"]]
    mismatches = []
    for position, query in enumerate(queries):
        terms = set(normalize_tokens(query, synonyms))
        expected = {new_id for new_id, doc_terms in live_terms
                    if terms & doc_terms}
        actual = {hit["doc_id"] for hit in
                  bm25_search(new, query, k=max(1, new["stats"]["doc_count"]))}
        if expected != actual:
            mismatches.append(position)
    return {
        "query_count": len(queries),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "ok": len(mismatches) == 0,
    }


def cache_key(version, query_tokens, synonyms=None):
    terms = sorted(set(normalize_tokens(query_tokens, synonyms or {})))
    return "v{}:".format(version) + " ".join(terms)


def cutover(state, new_index):
    verify_v2(new_index)
    return {
        "serving_version": 2,
        "cache": {},
        "history": list(state.get("history", [])) + ["cutover:v1->v2"],
        "index_checksum": new_index["checksum"],
    }


def rollback(state, old_index):
    if old_index.get("version") != 1:
        raise ValueError("rollback target is not a v1 bundle")
    return {
        "serving_version": 1,
        "cache": {},
        "history": list(state.get("history", [])) + ["rollback:v2->v1"],
        "index_checksum": None,
    }


def migrate_and_cutover(old, queries):
    new_index = build_v2(old)
    report = shadow_compare(old, new_index, queries)
    if not report["ok"]:
        raise RuntimeError("shadow comparison reported mismatches")
    state = cutover({"serving_version": 1, "cache": dict(old.get("cache", {})),
                     "history": []}, new_index)
    return {"index": new_index, "shadow": report, "state": state}

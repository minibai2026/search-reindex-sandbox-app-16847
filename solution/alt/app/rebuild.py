"""Clean-room rebuild path for the v2 index bundle.

This module is the alternative repair strategy. Instead of fixing
the incremental dual-write pipeline in place, it rebuilds the v2
bundle from the live documents in one grouping pass and derives
every column, posting list and statistic from that grouping. The
stale v1 statistics, segment layout and cache are read for
nothing; they cannot contaminate the result because no code path
here touches them.

The public contract is identical to the task specification. The
facades in migrate.py and query_api.py delegate here, so serving
reads and migration writes share one definition of normalization,
ranking and alias state instead of two that can drift apart.
"""
import hashlib
import json
import math
from collections import Counter


def _folded_synonyms(synonyms):
    """Synonym table with folded keys and values, chains resolved."""
    table = {}
    for surface, canonical in dict(synonyms or {}).items():
        key = str(surface).strip().lower()
        value = str(canonical).strip().lower()
        if key and value and key != value:
            table[key] = value
    resolved = {}
    for surface in table:
        seen = set()
        current = surface
        while current in table and current not in seen:
            seen.add(current)
            current = table[current]
        resolved[surface] = current
    return resolved


def normalize_tokens(tokens, synonyms):
    """Strip, lower-case, map synonyms, drop blanks, keep duplicates."""
    table = _folded_synonyms(synonyms)
    result = []
    for raw in tokens:
        cleaned = str(raw).strip().lower()
        if cleaned:
            result.append(table.get(cleaned, cleaned))
    return result


def _digest(index):
    body = {name: value for name, value in index.items()
            if name != "checksum"}
    text = json.dumps(body, ensure_ascii=True, separators=(",", ":"),
                      sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_v2(old):
    """Group live documents once and derive the whole v2 bundle."""
    if not isinstance(old, dict) or old.get("version") != 1:
        raise ValueError("expected a v1 segment bundle")
    synonyms = dict(old.get("target_synonyms", {}))
    live = [doc for doc in old["docs"] if not doc["deleted"]]
    live.sort(key=lambda doc: doc["id"])
    docs = []
    features = {}
    id_map = {}
    posting_groups = {}
    length_total = 0
    for new_id, source in enumerate(live):
        id_map[str(source["id"])] = new_id
        tokens = normalize_tokens(source["tokens"], synonyms)
        length_total += len(tokens)
        docs.append({
            "id": new_id,
            "old_id": source["id"],
            "tokens": tokens,
            "length": len(tokens),
            "category": source["category"],
            "popularity": source["popularity"],
        })
        for term, tf in Counter(tokens).items():
            posting_groups.setdefault(term, []).append([new_id, tf])
        vector = [float(value) for value in source["features"]]
        scale = math.hypot(*vector) if vector else 0.0
        features[str(new_id)] = ([value / scale for value in vector]
                                 if scale > 0 else vector)
    terms = sorted(posting_groups)
    segment_total = len(old.get("segments", [])) or 1
    segments = [
        {"segment_id": segment_id,
         "doc_ids": [doc["id"] for doc in docs
                     if doc["id"] % segment_total == segment_id]}
        for segment_id in range(segment_total)
    ]
    index = {
        "format": "segment-bundle",
        "version": 2,
        "tokenizer": "tok-v2",
        "synonyms_version": 2,
        "synonyms": synonyms,
        "id_map": id_map,
        "docs": docs,
        "doc_values": {
            "category": [doc["category"] for doc in docs],
            "popularity": [doc["popularity"] for doc in docs],
            "length": [doc["length"] for doc in docs],
        },
        "terms": terms,
        "postings": {term: posting_groups[term] for term in terms},
        "stats": {
            "doc_count": len(docs),
            "avgdl": length_total / len(docs) if docs else 0.0,
            "df": {term: len(posting_groups[term]) for term in terms},
        },
        "features": features,
        "cache": {},
        "cache_namespace": "v2",
        "segments": segments,
    }
    index["checksum"] = _digest(index)
    return index


def verify_v2(index):
    """Collect every inconsistency, then raise once with all of them."""
    problems = []
    if index.get("version") != 2:
        problems.append("version")
    if index.get("checksum") != _digest(index):
        problems.append("checksum")
    docs = index["docs"]
    if [doc["id"] for doc in docs] != list(range(len(docs))):
        problems.append("ids")
    columns = index["doc_values"]
    for column in ("category", "popularity", "length"):
        if len(columns[column]) != len(docs):
            problems.append("column:" + column)
    if len(columns["category"]) == len(docs):
        if columns["category"] != [doc["category"] for doc in docs]:
            problems.append("category-values")
        if columns["popularity"] != [doc["popularity"] for doc in docs]:
            problems.append("popularity-values")
        if columns["length"] != [doc["length"] for doc in docs]:
            problems.append("length-values")
    if sorted(index["features"], key=int) != [str(doc["id"])
                                              for doc in docs]:
        problems.append("features")
    if index["terms"] != sorted(index["postings"]):
        problems.append("terms")
    for term, posting in index["postings"].items():
        if [entry[0] for entry in posting] != sorted(
                entry[0] for entry in posting):
            problems.append("posting-order")
        if index["stats"]["df"].get(term) != len(posting):
            problems.append("df")
    if index["stats"]["doc_count"] != len(docs):
        problems.append("doc_count")
    total_length = sum(doc["length"] for doc in docs)
    expected_avgdl = total_length / len(docs) if docs else 0.0
    if index["stats"]["avgdl"] != expected_avgdl:
        problems.append("avgdl")
    seen = [doc_id for segment in index["segments"]
            for doc_id in segment["doc_ids"]]
    if sorted(seen) != list(range(len(docs))):
        problems.append("segments")
    if index.get("cache_namespace") != "v2":
        problems.append("cache_namespace")
    if problems:
        raise ValueError(
            "inconsistent v2 index: " + ",".join(sorted(set(problems))))
    return True


def bm25_search(index, query_tokens, k=10):
    """BM25 with de-duplicated terms, positive scores, id tie-break."""
    if k <= 0 or index["stats"]["doc_count"] == 0:
        return []
    wanted = []
    for term in normalize_tokens(query_tokens, index.get("synonyms", {})):
        if term not in wanted:
            wanted.append(term)
    total = index["stats"]["doc_count"]
    average = index["stats"]["avgdl"] or 1.0
    totals = {}
    for term in wanted:
        df = index["stats"]["df"].get(term, 0)
        if df == 0:
            continue
        idf = math.log(1.0 + (total - df + 0.5) / (df + 0.5))
        for doc_id, tf in index["postings"].get(term, []):
            doc_length = index["doc_values"]["length"][doc_id]
            part = idf * tf * 2.5 / (
                tf + 1.5 * (0.25 + 0.75 * doc_length / average))
            totals[doc_id] = totals.get(doc_id, 0.0) + part
    ordered = sorted(totals.items(), key=lambda pair: (-pair[1], pair[0]))
    return [{"doc_id": doc_id, "score": score}
            for doc_id, score in ordered if score > 0][:k]


def recommend(index, seed_doc_id, k=5):
    """Cosine neighbours of the seed row, seed excluded."""
    if str(seed_doc_id) not in index["features"]:
        raise ValueError("unknown seed document")
    if k <= 0:
        return []
    seed = index["features"][str(seed_doc_id)]
    seed_length = math.hypot(*seed) or 1.0
    rows = []
    for key, vector in index["features"].items():
        doc_id = int(key)
        if doc_id == seed_doc_id:
            continue
        denominator = seed_length * (math.hypot(*vector) or 1.0)
        score = math.fsum(a * b for a, b in zip(seed, vector))
        rows.append((doc_id, score / denominator))
    rows.sort(key=lambda pair: (-pair[1], pair[0]))
    return [{"doc_id": doc_id, "score": score}
            for doc_id, score in rows[:k]]


def shadow_compare(old, new, queries):
    """Recall equivalence between live old documents and the rebuild."""
    synonyms = new.get("synonyms", {})
    live = [
        (new["id_map"][str(doc["id"])],
         set(normalize_tokens(doc["tokens"], synonyms)))
        for doc in old["docs"] if not doc["deleted"]
    ]
    mismatches = []
    for position, query in enumerate(queries):
        terms = set(normalize_tokens(query, synonyms))
        expected = {new_id for new_id, doc_terms in live
                    if terms.intersection(doc_terms)}
        found = {hit["doc_id"] for hit in bm25_search(
            new, query, k=max(1, new["stats"]["doc_count"]))}
        if expected != found:
            mismatches.append(position)
    return {
        "query_count": len(queries),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "ok": not mismatches,
    }


def cache_key(version, query_tokens, synonyms=None):
    """Version-namespaced key from sorted unique normalized terms."""
    unique = []
    for term in normalize_tokens(query_tokens, synonyms or {}):
        if term not in unique:
            unique.append(term)
    return "v{}:".format(version) + " ".join(sorted(unique))


def cutover(state, new_index):
    """Verify the rebuild, then move the alias with an empty cache."""
    verify_v2(new_index)
    history = list(state.get("history", []))
    history.append("cutover:v1->v2")
    return {
        "serving_version": 2,
        "cache": {},
        "history": history,
        "index_checksum": new_index["checksum"],
    }


def rollback(state, old_index):
    """Return serving to the v1 bundle with an empty cache."""
    if old_index.get("version") != 1:
        raise ValueError("rollback target is not a v1 bundle")
    history = list(state.get("history", []))
    history.append("rollback:v2->v1")
    return {
        "serving_version": 1,
        "cache": {},
        "history": history,
        "index_checksum": None,
    }


def migrate_and_cutover(old, queries):
    """Rebuild, shadow-compare, and cut over only on a clean report."""
    migrated = build_v2(old)
    report = shadow_compare(old, migrated, queries)
    if not report["ok"]:
        raise RuntimeError("shadow comparison reported mismatches")
    initial = {
        "serving_version": 1,
        "cache": dict(old.get("cache", {})),
        "history": [],
    }
    return {
        "index": migrated,
        "shadow": report,
        "state": cutover(initial, migrated),
    }

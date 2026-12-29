"""Alternative migration built around grouping passes instead of counters.

The public contract is identical to the task specification. Internally
this variant first groups live documents, then derives every v2 column
from that grouping with explicit loops and heap-free ranking helpers.
"""
import hashlib
import json
import math


def normalize_tokens(tokens, synonyms):
    result = []
    for raw in tokens:
        token = str(raw).strip().lower()
        if token:
            result.append(synonyms[token] if token in synonyms else token)
    return result


def _digest(index):
    body = {name: value for name, value in index.items() if name != "checksum"}
    text = json.dumps(body, ensure_ascii=True, separators=(",", ":"),
                      sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_v2(old):
    if old.get("version") != 1:
        raise ValueError("expected a v1 segment bundle")
    synonyms = dict(old.get("target_synonyms", {}))
    live = [d for d in old["docs"] if not d["deleted"]]
    live.sort(key=lambda d: d["id"])
    docs, features, id_map = [], {}, {}
    posting_groups = {}
    length_total = 0
    for new_id, source in enumerate(live):
        id_map[str(source["id"])] = new_id
        tokens = normalize_tokens(source["tokens"], synonyms)
        length_total += len(tokens)
        docs.append({"id": new_id, "old_id": source["id"], "tokens": tokens,
                     "length": len(tokens), "category": source["category"],
                     "popularity": source["popularity"]})
        frequencies = {}
        for token in tokens:
            frequencies[token] = frequencies.get(token, 0) + 1
        for term, tf in frequencies.items():
            posting_groups.setdefault(term, []).append([new_id, tf])
        vector = [float(x) for x in source["features"]]
        scale = math.hypot(*vector) if vector else 0.0
        features[str(new_id)] = ([x / scale for x in vector]
                                 if scale > 0 else vector)
    terms = sorted(posting_groups)
    segment_total = len(old.get("segments", [])) or 1
    segments = [{"segment_id": s,
                 "doc_ids": [d["id"] for d in docs
                             if d["id"] % segment_total == s]}
                for s in range(segment_total)]
    index = {
        "format": "segment-bundle", "version": 2, "tokenizer": "tok-v2",
        "synonyms_version": 2, "synonyms": synonyms, "id_map": id_map,
        "docs": docs,
        "doc_values": {
            "category": [d["category"] for d in docs],
            "popularity": [d["popularity"] for d in docs],
            "length": [d["length"] for d in docs],
        },
        "terms": terms,
        "postings": {term: posting_groups[term] for term in terms},
        "stats": {
            "doc_count": len(docs),
            "avgdl": length_total / len(docs) if docs else 0.0,
            "df": {term: len(posting_groups[term]) for term in terms},
        },
        "features": features, "cache": {}, "cache_namespace": "v2",
        "segments": segments,
    }
    index["checksum"] = _digest(index)
    return index


def verify_v2(index):
    problems = []
    if index.get("version") != 2:
        problems.append("version")
    if index.get("checksum") != _digest(index):
        problems.append("checksum")
    docs = index["docs"]
    if [d["id"] for d in docs] != list(range(len(docs))):
        problems.append("ids")
    for column in ("category", "popularity", "length"):
        if len(index["doc_values"][column]) != len(docs):
            problems.append(column)
    if sorted(index["features"], key=int) != [str(d["id"]) for d in docs]:
        problems.append("features")
    for term, posting in index["postings"].items():
        if [e[0] for e in posting] != sorted(e[0] for e in posting):
            problems.append("posting-order")
        if index["stats"]["df"].get(term) != len(posting):
            problems.append("df")
    if index["stats"]["doc_count"] != len(docs):
        problems.append("doc_count")
    if problems:
        raise ValueError("inconsistent v2 index: " + ",".join(sorted(set(problems))))
    return True


def bm25_search(index, query_tokens, k=10):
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
            dl = index["doc_values"]["length"][doc_id]
            part = idf * tf * 2.5 / (tf + 1.5 * (0.25 + 0.75 * dl / average))
            totals[doc_id] = totals.get(doc_id, 0.0) + part
    ordered = sorted(totals.items(), key=lambda pair: (-pair[1], pair[0]))
    return [{"doc_id": d, "score": s} for d, s in ordered if s > 0][:k]


def recommend(index, seed_doc_id, k=5):
    if str(seed_doc_id) not in index["features"]:
        raise ValueError("unknown seed document")
    seed = index["features"][str(seed_doc_id)]
    seed_len = math.hypot(*seed) or 1.0
    rows = []
    for key in index["features"]:
        if int(key) == seed_doc_id:
            continue
        vector = index["features"][key]
        denom = seed_len * (math.hypot(*vector) or 1.0)
        rows.append((int(key),
                     math.fsum(a * b for a, b in zip(seed, vector)) / denom))
    rows.sort(key=lambda pair: (-pair[1], pair[0]))
    return [{"doc_id": d, "score": s} for d, s in rows[:max(0, k)]]


def shadow_compare(old, new, queries):
    live = [(new["id_map"][str(d["id"])],
             set(normalize_tokens(d["tokens"], new.get("synonyms", {}))))
            for d in old["docs"] if not d["deleted"]]
    bad = []
    for pos, query in enumerate(queries):
        terms = set(normalize_tokens(query, new.get("synonyms", {})))
        expected = {new_id for new_id, doc_terms in live
                    if terms.intersection(doc_terms)}
        found = {h["doc_id"] for h in bm25_search(
            new, query, k=max(1, new["stats"]["doc_count"]))}
        if expected != found:
            bad.append(pos)
    return {"query_count": len(queries), "mismatch_count": len(bad),
            "mismatches": bad, "ok": not bad}


def cache_key(version, query_tokens, synonyms=None):
    unique = []
    for term in normalize_tokens(query_tokens, synonyms or {}):
        if term not in unique:
            unique.append(term)
    return "v{}:".format(version) + " ".join(sorted(unique))


def cutover(state, new_index):
    verify_v2(new_index)
    history = list(state.get("history", []))
    history.append("cutover:v1->v2")
    return {"serving_version": 2, "cache": {}, "history": history,
            "index_checksum": new_index["checksum"]}


def rollback(state, old_index):
    if old_index.get("version") != 1:
        raise ValueError("rollback target is not a v1 bundle")
    history = list(state.get("history", []))
    history.append("rollback:v2->v1")
    return {"serving_version": 1, "cache": {}, "history": history,
            "index_checksum": None}


def migrate_and_cutover(old, queries):
    migrated = build_v2(old)
    report = shadow_compare(old, migrated, queries)
    if not report["ok"]:
        raise RuntimeError("shadow comparison reported mismatches")
    initial = {"serving_version": 1, "cache": dict(old.get("cache", {})),
               "history": []}
    return {"index": migrated, "shadow": report,
            "state": cutover(initial, migrated)}

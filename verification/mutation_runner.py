"""Semantic mutants applied to the reference migration module.

Each entry rewrites one behavior-bearing line of the reference source.
The orchestrator runs the full grading suite against every mutant in
an isolated workspace copy and records whether the suite rejects it.
"""

MUTANTS = [
    ("version-field", '"version": 2,', '"version": 3,'),
    ("tokenizer-version", '"tokenizer": "tok-v2",', '"tokenizer": "tok-v9",'),
    ("synonym-version", '"synonyms_version": 2,', '"synonyms_version": 1,'),
    ("id-order-reversed",
     'sorted((d for d in old["docs"] if not d["deleted"]),',
     'sorted((d for d in old["docs"] if not d["deleted"]), reverse=True,'),
    ("tombstones-kept", 'if not d["deleted"]', 'if True'),
    ("no-lowercasing", ".strip().lower()", ".strip()"),
    ("no-synonym-mapping", "synonyms.get(cleaned, cleaned)", "cleaned"),
    ("duplicates-dropped", "    return out\n",
     "    return list(dict.fromkeys(out))\n"),
    ("df-double-counted", "df[term] += 1", "df[term] += 2"),
    ("avgdl-wrong-denominator", "total_length / len(docs)",
     "total_length / (len(docs) + 1)"),
    ("term-frequency-flattened",
     "postings_map[term].append([new_id, counts[term]])",
     "postings_map[term].append([new_id, 1])"),
    ("terms-reversed", '"terms": sorted(postings_map),',
     '"terms": sorted(postings_map, reverse=True),'),
    ("features-not-normalized", "vector = [x / norm for x in vector]",
     "vector = [x / 1.0 for x in vector]"),
    ("cache-retained",
     '"cache": {},\n        "cache_namespace": "v2",',
     '"cache": dict(old.get("cache", {})),\n        "cache_namespace": "v2",'),
    ("cache-namespace-stale", '"cache_namespace": "v2",',
     '"cache_namespace": "v1",'),
    ("segment-dropped", "for s in range(segment_count)]",
     "for s in range(segment_count - 1)]"),
    ("checksum-constant",
     'return hashlib.sha256(canonical.encode("utf-8")).hexdigest()',
     'return "0" * 64'),
    ("verify-always-true",
     'def verify_v2(index):\n    if index.get("version") != 2:',
     'def verify_v2(index):\n    return True\n    if index.get("version") != 2:'),
    ("bm25-k1-changed", "K1 = 1.5", "K1 = 0.5"),
    ("bm25-b-removed", "B = 0.75", "B = 0.0"),
    ("idf-formula-changed", "(doc_count - df + 0.5) / (df + 0.5)",
     "(doc_count - df) / df"),
    ("bm25-tie-break-reversed",
     "if score > 0),\n                    key=lambda item: (-item[1], item[0]))",
     "if score > 0),\n                    key=lambda item: (-item[1], -item[0]))"),
    ("bm25-k-overflow", "ranked[:k]", "ranked[:k + 1]"),
    ("recommend-seed-included",
     "if doc_id == seed_doc_id:\n            continue",
     "if False:\n            continue"),
    ("cosine-denominator-dropped", "dot / (seed_norm * norm)", "dot"),
    ("shadow-always-ok", '"ok": len(mismatches) == 0,', '"ok": True,'),
    ("cache-key-version-dropped",
     'return "v{}:".format(version) + " ".join(terms)',
     'return " ".join(terms)'),
    ("cutover-cache-retained",
     '"cache": {},\n        "history": list(state.get("history", [])) + ["cutover:v1->v2"],',
     '"cache": dict(state.get("cache", {})),\n        "history": list(state.get("history", [])) + ["cutover:v1->v2"],'),
    ("rollback-stays-on-v2",
     '"serving_version": 1,\n        "cache": {},\n        "history": list(state.get("history", [])) + ["rollback:v2->v1"],',
     '"serving_version": 2,\n        "cache": {},\n        "history": list(state.get("history", [])) + ["rollback:v2->v1"],'),
    ("doc-values-length-shifted", '"length": [d["length"] for d in docs],',
     '"length": [d["length"] + 1 for d in docs],'),
]


def apply_mutant(source, mutant):
    name, old, new = mutant
    if source.count(old) != 1:
        raise ValueError("mutant {} anchor count is {}".format(
            name, source.count(old)))
    return source.replace(old, new)

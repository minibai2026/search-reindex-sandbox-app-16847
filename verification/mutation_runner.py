"""Semantic mutants applied to the reference repair strategy.

Each entry rewrites one behaviour-bearing line in one module of
the reference-patched tree. The orchestrator overlays the mutated
module onto a clean reference workspace, runs the full grading
suite in isolation, and records whether the suite rejects it. A
mutant that survives means the suite cannot see that behaviour,
which is exactly what this gate exists to catch.
"""

MUTANTS = [
    ("version-field", "inverted_index_v2.py",
     '"version": 2,', '"version": 3,'),
    ("tokenizer-version", "inverted_index_v2.py",
     '"tokenizer": "tok-v2",', '"tokenizer": "tok-v9",'),
    ("synonym-version", "inverted_index_v2.py",
     '"synonyms_version": 2,', '"synonyms_version": 1,'),
    ("id-order-reversed", "inverted_index_v1.py",
     'key=lambda d: d["id"])',
     'key=lambda d: d["id"], reverse=True)'),
    ("tombstones-kept", "inverted_index_v1.py",
     'if not d["deleted"]', 'if True'),
    ("no-lowercasing", "tokenizer.py",
     "cleaned = str(token).strip().lower()",
     "cleaned = str(token).strip()"),
    ("no-synonym-mapping", "tokenizer.py",
     "out.append(self.graph.resolve(cleaned))",
     "out.append(cleaned)"),
    ("duplicates-dropped", "tokenizer.py",
     "        return out\n",
     "        return list(dict.fromkeys(out))\n"),
    ("df-double-counted", "inverted_index_v2.py",
     "df[term] += 1", "df[term] += 2"),
    ("avgdl-wrong-denominator", "inverted_index_v2.py",
     '"avgdl": (total_length / len(docs)) if docs else 0.0,',
     '"avgdl": (total_length / (len(docs) + 1)) if docs else 0.0,'),
    ("term-frequency-flattened", "inverted_index_v2.py",
     'postings_map[term].append([doc["id"], counts[term]])',
     'postings_map[term].append([doc["id"], 1])'),
    ("terms-reversed", "inverted_index_v2.py",
     '"terms": sorted(postings_map),',
     '"terms": sorted(postings_map, reverse=True),'),
    ("features-not-normalized", "feature_store.py",
     "vector = [x / norm for x in row]",
     "vector = [x / 1.0 for x in row]"),
    ("cache-retained", "inverted_index_v2.py",
     '"cache": {},\n            "cache_namespace": "v2",',
     '"cache": {"v1:car": [0]},\n            "cache_namespace": "v2",'),
    ("cache-namespace-stale", "inverted_index_v2.py",
     '"cache_namespace": "v2",',
     '"cache_namespace": "v1",'),
    ("segment-dropped", "inverted_index_v2.py",
     "for s in range(self.segment_count)]",
     "for s in range(self.segment_count - 1)]"),
    ("segment-old-ids", "inverted_index_v2.py",
     'segments[doc["id"] % self.segment_count]["doc_ids"].append(doc["id"])',
     'segments[doc["id"] % self.segment_count]["doc_ids"].append(doc["old_id"])'),
    ("checksum-constant", "inverted_index_v2.py",
     'return hashlib.sha256(canonical.encode("utf-8")).hexdigest()',
     'return "0" * 64'),
    ("verify-always-true", "inverted_index_v2.py",
     '    if index.get("version") != 2:\n'
     '        raise ValueError("index version is not 2")',
     '    return True\n'
     '    if index.get("version") != 2:\n'
     '        raise ValueError("index version is not 2")'),
    ("bm25-k1-changed", "bm25_ranker.py",
     "K1 = 1.5", "K1 = 0.5"),
    ("bm25-b-removed", "bm25_ranker.py",
     "B = 0.75", "B = 0.0"),
    ("idf-formula-changed", "bm25_ranker.py",
     "(doc_count - df + 0.5) / (df + 0.5)",
     "(doc_count - df) / df"),
    ("bm25-tie-break-reversed", "bm25_ranker.py",
     "if score > 0),\n                        key=lambda item: (-item[1], item[0]))",
     "if score > 0),\n                        key=lambda item: (-item[1], -item[0]))"),
    ("bm25-k-overflow", "bm25_ranker.py",
     "ranked[:k]", "ranked[:k + 1]"),
    ("recommend-seed-included", "feature_store.py",
     "            if doc_id == seed_doc_id:\n                continue",
     "            if False:\n                continue"),
    ("cosine-denominator-dropped", "feature_store.py",
     "return dot / (seed_norm * norm)",
     "return dot"),
    ("shadow-always-ok", "drift_verifier.py",
     '"ok": len(mismatches) == 0,',
     '"ok": True,'),
    ("cache-key-version-dropped", "tokenizer.py",
     'return "v{}:".format(version) + " ".join(terms)',
     'return " ".join(terms)'),
    ("cutover-cache-retained", "alias_router.py",
     '"cache": {},\n        "history": list(state.get("history", [])) + [CUTOVER_LABEL],',
     '"cache": dict(state.get("cache", {})),\n        "history": list(state.get("history", [])) + [CUTOVER_LABEL],'),
    ("rollback-stays-on-v2", "alias_router.py",
     '"serving_version": 1,\n        "cache": {},\n        "history": list(state.get("history", [])) + [ROLLBACK_LABEL],',
     '"serving_version": 2,\n        "cache": {},\n        "history": list(state.get("history", [])) + [ROLLBACK_LABEL],'),
    ("doc-values-length-shifted", "inverted_index_v2.py",
     '"length": [d["length"] for d in docs],',
     '"length": [d["length"] + 1 for d in docs],'),
    ("scanner-skips-document", "backfill_scanner.py",
     "offset += len(batch)",
     "offset += len(batch) + 1"),
]


def apply_mutant(source, mutant):
    """Return the mutated source for one module, anchor checked."""
    name, _module, old, new = mutant
    if source.count(old) != 1:
        raise ValueError("mutant {} anchor count is {}".format(
            name, source.count(old)))
    return source.replace(old, new)

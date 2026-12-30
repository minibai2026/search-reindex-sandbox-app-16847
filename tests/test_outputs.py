"""Behavior-only grading tests for the search reindex migration.

Tests observe the public migration API and generated artifacts. They do
not import any reference implementation module.
"""
import copy
import hashlib
import json
import math
import os
import sys
import unittest
from pathlib import Path

APP_DIR = Path(os.environ.get(
    "SEARCH_APP_DIR", Path(__file__).resolve().parents[1] / "workspace"))
sys.path.insert(0, str(APP_DIR))

from app.fixtures import SYNONYMS_V2, make_old_index, make_queries  # noqa: E402
from app.migrate import (  # noqa: E402
    bm25_search, build_v2, cache_key, cutover, migrate_and_cutover,
    normalize_tokens, recommend, rollback, shadow_compare, verify_v2,
)


def small_old():
    return {
        "format": "segment-bundle", "version": 1, "tokenizer": "tok-v1",
        "synonyms_version": 1, "target_synonyms": dict(SYNONYMS_V2),
        "docs": [
            {"id": 90, "tokens": ["Autos", "car", "road"], "deleted": False,
             "category": "vehicles", "popularity": 0.9,
             "features": [1.0, 0.0, 0.0]},
            {"id": 40, "tokens": ["phones", "screen"], "deleted": False,
             "category": "devices", "popularity": 0.5,
             "features": [0.0, 2.0, 0.0]},
            {"id": 70, "tokens": ["car", "ghostterm"], "deleted": True,
             "category": "vehicles", "popularity": 0.1,
             "features": [1.0, 1.0, 0.0]},
            {"id": 120, "tokens": ["road", "road", "film"], "deleted": False,
             "category": "media", "popularity": 0.3,
             "features": [0.6, 0.8, 0.0]},
        ],
        "segments": [{"segment_id": 0, "doc_ids": [90, 40]},
                     {"segment_id": 1, "doc_ids": [70, 120]}],
        "stats": {"doc_count": 4, "avgdl": 99.0, "df": {"car": 99}},
        "cache": {"v1:car": [90]},
    }


def resign(index):
    """Recompute the canonical checksum after a deliberate tamper."""
    payload = {k: v for k, v in index.items() if k != "checksum"}
    canonical = json.dumps(payload, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=True)
    index["checksum"] = hashlib.sha256(
        canonical.encode("utf-8")).hexdigest()
    return index


class SchemaTests(unittest.TestCase):
    """M1: v2 schema, id space and column alignment (13 checks)."""

    def setUp(self):
        self.old = small_old()
        self.new = build_v2(self.old)

    def test_version_and_tokenizer_move_together(self):
        self.assertEqual(self.new["version"], 2)
        self.assertEqual(self.new["tokenizer"], "tok-v2")
        self.assertEqual(self.new["synonyms_version"], 2)

    def test_tombstoned_documents_are_dropped(self):
        self.assertEqual([d["old_id"] for d in self.new["docs"]], [40, 90, 120])
        self.assertNotIn("ghostterm", self.new["postings"])

    def test_id_map_is_contiguous_in_old_id_order(self):
        self.assertEqual(self.new["id_map"], {"40": 0, "90": 1, "120": 2})
        self.assertEqual([d["id"] for d in self.new["docs"]], [0, 1, 2])

    def test_tokens_are_lowered_and_synonym_mapped(self):
        self.assertEqual(self.new["docs"][1]["tokens"], ["car", "car", "road"])
        self.assertEqual(self.new["docs"][0]["tokens"], ["phone", "screen"])

    def test_normalize_preserves_duplicates_and_drops_blanks(self):
        self.assertEqual(
            normalize_tokens([" Autos ", "", "CAR", "car"], SYNONYMS_V2),
            ["car", "car", "car"])

    def test_terms_are_sorted(self):
        self.assertEqual(self.new["terms"], sorted(self.new["terms"]))
        self.assertEqual(set(self.new["terms"]), set(self.new["postings"]))

    def test_postings_are_sorted_with_term_frequencies(self):
        self.assertEqual(self.new["postings"]["car"], [[1, 2]])
        self.assertEqual(self.new["postings"]["road"], [[1, 1], [2, 2]])

    def test_doc_values_columns_align_with_documents(self):
        self.assertEqual(self.new["doc_values"]["category"],
                         ["devices", "vehicles", "media"])
        self.assertEqual(self.new["doc_values"]["length"], [2, 3, 3])
        self.assertEqual(self.new["doc_values"]["popularity"], [0.5, 0.9, 0.3])

    def test_features_follow_id_map_and_are_unit_length(self):
        self.assertEqual(sorted(self.new["features"], key=int), ["0", "1", "2"])
        for vector in self.new["features"].values():
            self.assertAlmostEqual(math.sqrt(sum(x * x for x in vector)), 1.0)
        self.assertEqual(self.new["features"]["0"], [0.0, 1.0, 0.0])

    def test_cache_is_invalidated_and_namespaced(self):
        self.assertEqual(self.new["cache"], {})
        self.assertEqual(self.new["cache_namespace"], "v2")

    def test_segments_partition_live_documents_once(self):
        seen = [doc_id for seg in self.new["segments"]
                for doc_id in seg["doc_ids"]]
        self.assertEqual(sorted(seen), [0, 1, 2])
        self.assertEqual(len(self.new["segments"]), 2)

    def test_empty_bundle_migrates_to_valid_empty_v2(self):
        old = small_old()
        old["docs"] = []
        old["segments"] = [{"segment_id": 0, "doc_ids": []}]
        new = build_v2(old)
        self.assertEqual(new["stats"]["doc_count"], 0)
        self.assertEqual(new["stats"]["avgdl"], 0.0)
        self.assertEqual(new["docs"], [])
        self.assertEqual(new["postings"], {})
        self.assertEqual(new["features"], {})
        self.assertEqual(new["id_map"], {})
        self.assertTrue(verify_v2(new))
        self.assertEqual(bm25_search(new, ["car"]), [])

    def test_fully_tombstoned_bundle_migrates_to_empty_v2(self):
        old = small_old()
        for doc in old["docs"]:
            doc["deleted"] = True
        new = build_v2(old)
        self.assertEqual(new["stats"]["doc_count"], 0)
        self.assertEqual(new["stats"]["avgdl"], 0.0)
        self.assertNotIn("ghostterm", new["postings"])
        self.assertNotIn("car", new["postings"])
        self.assertTrue(verify_v2(new))


class StatsSearchTests(unittest.TestCase):
    """M2: recomputed statistics and BM25 behavior (15 checks)."""

    def setUp(self):
        self.old = small_old()
        self.new = build_v2(self.old)

    def test_df_counts_live_documents_only(self):
        self.assertEqual(self.new["stats"]["df"]["car"], 1)
        self.assertEqual(self.new["stats"]["df"]["road"], 2)
        self.assertNotIn("ghostterm", self.new["stats"]["df"])

    def test_avgdl_and_doc_count_use_live_documents(self):
        self.assertEqual(self.new["stats"]["doc_count"], 3)
        self.assertAlmostEqual(self.new["stats"]["avgdl"], 8.0 / 3.0)

    def test_checksum_is_deterministic_across_rebuilds(self):
        self.assertEqual(build_v2(small_old())["checksum"],
                         self.new["checksum"])
        self.assertTrue(verify_v2(self.new))

    def test_verify_rejects_tampered_statistics(self):
        broken = copy.deepcopy(self.new)
        broken["stats"]["df"]["car"] = 7
        with self.assertRaises(ValueError):
            verify_v2(broken)

    def test_verify_rejects_wrong_version(self):
        broken = copy.deepcopy(self.new)
        broken["version"] = 1
        with self.assertRaises(ValueError):
            verify_v2(broken)

    def test_bm25_score_matches_published_formula(self):
        hits = bm25_search(self.new, ["road"], k=10)
        by_id = {h["doc_id"]: h["score"] for h in hits}
        idf = math.log(1.0 + (3 - 2 + 0.5) / (2 + 0.5))
        avgdl = 8.0 / 3.0
        expected_2 = idf * (2 * 2.5) / (2 + 1.5 * (0.25 + 0.75 * 3 / avgdl))
        expected_1 = idf * (1 * 2.5) / (1 + 1.5 * (0.25 + 0.75 * 3 / avgdl))
        self.assertAlmostEqual(by_id[2], expected_2, places=12)
        self.assertAlmostEqual(by_id[1], expected_1, places=12)
        self.assertEqual([h["doc_id"] for h in hits], [2, 1])

    def test_bm25_ties_break_by_document_id(self):
        old = small_old()
        old["docs"] = [
            {"id": 10, "tokens": ["car", "road"], "deleted": False,
             "category": "a", "popularity": 0.1, "features": [1.0]},
            {"id": 20, "tokens": ["car", "road"], "deleted": False,
             "category": "a", "popularity": 0.2, "features": [1.0]},
        ]
        hits = bm25_search(build_v2(old), ["car"])
        self.assertEqual([h["doc_id"] for h in hits], [0, 1])
        self.assertAlmostEqual(hits[0]["score"], hits[1]["score"])

    def test_bm25_unknown_term_returns_no_hits(self):
        self.assertEqual(bm25_search(self.new, ["nonexistentterm"]), [])

    def test_bm25_synonym_query_matches_canonical_term(self):
        hits = bm25_search(self.new, ["AUTOS"])
        self.assertEqual([h["doc_id"] for h in hits], [1])

    def test_bm25_respects_k_and_nonpositive_k(self):
        self.assertEqual(len(bm25_search(self.new, ["road"], k=1)), 1)
        self.assertEqual(bm25_search(self.new, ["road"], k=0), [])

    def test_bm25_duplicate_query_terms_count_once(self):
        once = bm25_search(self.new, ["road"])
        twice = bm25_search(self.new, ["road", "road"])
        self.assertEqual([h["doc_id"] for h in once],
                         [h["doc_id"] for h in twice])
        for a, b in zip(once, twice):
            self.assertAlmostEqual(a["score"], b["score"])

    def test_build_rejects_non_v1_input(self):
        with self.assertRaises(ValueError):
            build_v2(self.new)

    def test_checksum_matches_canonical_payload(self):
        payload = {k: v for k, v in self.new.items() if k != "checksum"}
        canonical = json.dumps(payload, sort_keys=True,
                               separators=(",", ":"), ensure_ascii=True)
        expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        self.assertEqual(self.new["checksum"], expected)

    def test_verify_rejects_misaligned_columns_with_valid_checksum(self):
        broken = copy.deepcopy(self.new)
        broken["doc_values"]["category"] = ["devices"]
        resign(broken)
        with self.assertRaises(ValueError):
            verify_v2(broken)
        shifted = copy.deepcopy(self.new)
        shifted["doc_values"]["length"] = [99, 99, 99]
        resign(shifted)
        with self.assertRaises(ValueError):
            verify_v2(shifted)

    def test_bm25_blank_query_returns_no_hits(self):
        self.assertEqual(bm25_search(self.new, []), [])
        self.assertEqual(bm25_search(self.new, ["", "   "]), [])
        self.assertEqual(bm25_search(self.new, ["road"], k=-3), [])


class RecommendCutoverTests(unittest.TestCase):
    """M3: recommendation features, shadow compare and cutover (14)."""

    def setUp(self):
        self.old = small_old()
        self.new = build_v2(self.old)

    def test_recommend_ranks_closest_feature_vector_first(self):
        hits = recommend(self.new, 1, k=2)
        self.assertEqual(hits[0]["doc_id"], 2)
        self.assertAlmostEqual(hits[0]["score"], 0.6, places=12)
        raw = {"features": {"0": [2.0, 0.0], "1": [1.0, 1.0],
                            "2": [0.0, 3.0]}}
        raw_hits = recommend(raw, 0, k=2)
        self.assertAlmostEqual(raw_hits[0]["score"], 2.0 ** -0.5, places=12)
        self.assertAlmostEqual(raw_hits[1]["score"], 0.0, places=12)

    def test_recommend_excludes_the_seed_document(self):
        hits = recommend(self.new, 0, k=10)
        self.assertNotIn(0, [h["doc_id"] for h in hits])
        self.assertEqual(len(hits), 2)

    def test_recommend_rejects_unknown_seed(self):
        with self.assertRaises(ValueError):
            recommend(self.new, 999)

    def test_recommend_respects_k(self):
        self.assertEqual(len(recommend(self.new, 1, k=1)), 1)
        self.assertEqual(recommend(self.new, 1, k=0), [])

    def test_shadow_compare_is_clean_after_migration(self):
        report = shadow_compare(self.old, self.new,
                                [["car"], ["autos"], ["road", "film"],
                                 ["ghostterm"], ["missing"]])
        self.assertTrue(report["ok"])
        self.assertEqual(report["mismatch_count"], 0)
        self.assertEqual(report["query_count"], 5)

    def test_shadow_compare_detects_a_missing_posting(self):
        broken = copy.deepcopy(self.new)
        del broken["postings"]["road"]
        broken["stats"]["df"].pop("road", None)
        report = shadow_compare(self.old, broken, [["car"], ["road"]])
        self.assertFalse(report["ok"])
        self.assertEqual(report["mismatches"], [1])

    def test_cache_key_carries_version_and_normalized_terms(self):
        self.assertEqual(cache_key(2, ["Autos", "road", "car"], SYNONYMS_V2),
                         "v2:car road")
        self.assertEqual(cache_key(1, ["car"], SYNONYMS_V2), "v1:car")

    def test_cutover_invalidates_cache_and_records_history(self):
        state = {"serving_version": 1, "cache": {"v1:car": [90]},
                 "history": ["boot"]}
        after = cutover(state, self.new)
        self.assertEqual(after["serving_version"], 2)
        self.assertEqual(after["cache"], {})
        self.assertEqual(after["history"], ["boot", "cutover:v1->v2"])
        self.assertEqual(after["index_checksum"], self.new["checksum"])
        self.assertEqual(state["serving_version"], 1)

    def test_cutover_rejects_a_tampered_index(self):
        broken = copy.deepcopy(self.new)
        broken["docs"][0]["category"] = "tampered"
        with self.assertRaises(ValueError):
            cutover({"serving_version": 1, "cache": {}, "history": []}, broken)

    def test_rollback_restores_v1_and_clears_cache(self):
        state = {"serving_version": 2, "cache": {"v2:car": [1]},
                 "history": ["cutover:v1->v2"]}
        after = rollback(state, self.old)
        self.assertEqual(after["serving_version"], 1)
        self.assertEqual(after["cache"], {})
        self.assertEqual(after["history"][-1], "rollback:v2->v1")
        with self.assertRaises(ValueError):
            rollback(state, self.new)

    def test_recommend_negative_k_returns_no_hits(self):
        self.assertEqual(recommend(self.new, 1, k=-1), [])

    def test_cache_key_sorts_dedupes_and_drops_blanks(self):
        self.assertEqual(
            cache_key(2, ["road", "Autos", "car", "", "road"],
                      SYNONYMS_V2),
            "v2:car road")
        self.assertEqual(cache_key(2, [], SYNONYMS_V2), "v2:")

    def test_cutover_does_not_mutate_input_state(self):
        state = {"serving_version": 1, "cache": {"v1:car": [90]},
                 "history": ["boot"], "index_checksum": None}
        snapshot = copy.deepcopy(state)
        after = cutover(state, self.new)
        self.assertEqual(state, snapshot)
        self.assertIsNot(after["history"], state["history"])
        back = rollback(after, self.old)
        self.assertIsNone(back["index_checksum"])
        self.assertEqual(back["cache"], {})

    def test_migrate_and_cutover_end_to_end(self):
        result = migrate_and_cutover(self.old, [["car"], ["phones"]])
        self.assertTrue(result["shadow"]["ok"])
        self.assertEqual(result["state"]["serving_version"], 2)
        self.assertEqual(result["state"]["cache"], {})
        self.assertTrue(verify_v2(result["index"]))


class ScaleTests(unittest.TestCase):
    """M4 output checks: seeded scale and held-out replay (2)."""

    def test_seeded_bundle_migrates_with_expected_live_count(self):
        old = make_old_index()
        again = make_old_index()
        self.assertEqual(old, again)
        live = sum(1 for d in old["docs"] if not d["deleted"])
        new = build_v2(old)
        self.assertEqual(new["stats"]["doc_count"], live)
        self.assertTrue(verify_v2(new))
        report = shadow_compare(old, new, make_queries(120))
        self.assertTrue(report["ok"], report)

    def test_large_bundle_and_held_out_queries(self):
        old = make_old_index(doc_count=3000, seed=424242)
        new = build_v2(old)
        live = sum(1 for d in old["docs"] if not d["deleted"])
        self.assertEqual(new["stats"]["doc_count"], live)
        held_out = make_queries(300, seed=31337)
        report = shadow_compare(old, new, held_out)
        self.assertTrue(report["ok"], report)
        hits = bm25_search(new, ["autos", "battery"], k=20)
        self.assertLessEqual(len(hits), 20)
        self.assertTrue(all(h["score"] > 0 for h in hits))


if __name__ == "__main__":
    unittest.main()

# Migrate the search index bundle to the v2 layout

## Starting point

The workspace contains a working but drifted search migration
system in `app/`. The modules split the platform along production
seams: `fixtures` builds the deterministic synthetic v1 bundle,
`inverted_index_v1` reads it, `backfill_scanner` walks it in
resumable batches, `dual_indexer` stages normalized records,
`tokenizer` owns surface-form cleanup and the synonym graph,
`inverted_index_v2` assembles the new bundle, `bm25_ranker` and
`feature_store` serve reads, `drift_verifier` shadow-compares old
and new recall, `alias_router` owns cutover and rollback,
`query_api` is the cached read facade, `storage_adapter` mirrors
the bundle into Postgres and Redis shapes, and `migrate` wires
everything into the public contract below.

Run `python3 -m app` from `workspace/` to inspect the starting
state. The system runs end to end, but its output drifts from the
contract: definitions that must change together, such as token
cleanup, id assignment order, corpus statistics, feature scaling
and cache namespacing, still follow v1 habits in places, and each
one contaminates the modules downstream of it. Find the coupled
defects and repair the system, in whichever modules they live,
using only the Python standard library and no file or network
access from migration code. Keep the public functions in
`app/migrate.py` and their signatures intact.

## The v1 bundle

A v1 bundle is a dictionary with `version` 1, `tokenizer` tok-v1,
`synonyms_version` 1, a `target_synonyms` mapping for the v2 graph,
`docs`, `segments`, stale `stats`, and a `cache` keyed under the v1
namespace. Each document carries a non-contiguous `id`, raw `tokens`
that may include upper-case and synonym surface forms, a `deleted`
tombstone flag, `category`, `popularity`, and a recommendation
`features` vector. The stored statistics deliberately count
tombstoned documents and raw tokens, so they must never be reused.

## Required v2 behavior

1. `normalize_tokens(tokens, synonyms)` strips, lower-cases and maps
   each token through the synonym graph, drops blanks, and preserves
   duplicates because term frequency depends on them.
2. `build_v2(old)` rejects non-v1 input with `ValueError`, never
   mutates its input, drops tombstones, and remaps live documents to
   contiguous new ids starting at 0 in ascending old-id order. The
   result carries `version` 2, `tokenizer` tok-v2,
   `synonyms_version` 2, the synonym mapping, an `id_map` from string
   old id to new id, normalized `docs`, aligned columnar
   `doc_values` for category, popularity and length, sorted `terms`,
   `postings` mapping each term to `[new_id, term_frequency]` pairs
   sorted by new id, recomputed `stats` with live `doc_count`,
   live `avgdl` and live-only `df`, `features` keyed by string new id
   with L2-normalized vectors, an empty `cache` with
   `cache_namespace` v2, `segments` preserving the old segment count
   and partitioning live ids exactly once, and a `checksum` that is
   the SHA-256 of the canonical JSON payload without the checksum
   field itself, using sorted keys and compact separators.
3. `verify_v2(index)` returns True only for a consistent v2 index and
   raises `ValueError` for a wrong version, checksum mismatch,
   non-contiguous ids, misaligned columns or feature rows, unsorted
   postings, or statistics that disagree with the postings.
4. `bm25_search(index, query_tokens, k=10)` normalizes and
   de-duplicates query terms, scores with BM25 using k1 1.5 and b
   0.75, inverse document frequency
   `log(1 + (N - df + 0.5) / (df + 0.5))`, returns only positive
   scores as `{"doc_id": ..., "score": ...}` dictionaries, breaks
   ties by ascending document id, and honors `k`, including
   non-positive `k` returning an empty list.
5. `recommend(index, seed_doc_id, k=5)` ranks every other document by
   cosine similarity over migrated feature rows, excludes the seed,
   breaks ties by ascending document id, honors `k`, and raises
   `ValueError` for an unknown seed.
6. `shadow_compare(old, new, queries)` compares, per query, the set
   of live old documents containing any normalized query term, mapped
   through `id_map`, against the full BM25 result set of the new
   index. It returns `query_count`, `mismatch_count`, the list of
   mismatching query positions, and `ok`.
7. `cache_key(version, query_tokens, synonyms=None)` returns the
   version-namespaced key built from sorted unique normalized terms,
   for example `v2:car road`.
8. `cutover(state, new_index)` verifies the index first, then returns
   a new state serving version 2 with an empty cache, the history
   extended by `cutover:v1->v2`, and the index checksum recorded. The
   input state is not mutated.
9. `rollback(state, old_index)` accepts only a v1 bundle, returns a
   state serving version 1 with an empty cache and history extended
   by `rollback:v2->v1`, and clears the recorded checksum.
10. `migrate_and_cutover(old, queries)` builds v2, shadow-compares
    the replay queries, raises `RuntimeError` on any mismatch, and
    otherwise cuts over from a state seeded with the old cache.

## Constraints

Work offline. Do not read grading material, hardcode fixture ids or
expected rankings, open files, or import anything outside the standard
library. Held-out bundles and queries use different seeds and sizes,
so the implementation must follow the contract rather than the sample
data. Empty and fully tombstoned bundles must still produce a valid
v2 index with zero documents and zero average length.

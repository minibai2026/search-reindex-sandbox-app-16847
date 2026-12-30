"""Search reindex migration sandbox package.

The package models one production-shaped migration: a v1 segment
bundle with tombstoned documents, stale corpus statistics and a v1
query cache must become a v2 bundle with a new tokenizer, a new
synonym graph, a contiguous document id space, rebuilt postings,
live-only BM25 statistics, remapped recommendation features and an
empty v2 cache namespace. The modules split that work along the
same seams a real search platform would use, so a defect in one
seam shows up as drift in the others instead of staying local.

Data flows from fixtures and inverted_index_v1 through
backfill_scanner and dual_indexer into inverted_index_v2, while
tokenizer owns surface-form cleanup, bm25_ranker and feature_store
serve reads, drift_verifier gates the swap, alias_router owns the
serving state machine, query_api is the cached read facade,
storage_adapter mirrors the bundle into Postgres and Redis shapes,
db_client and cache_client talk to the live services over TCP,
http_service serves the bundle over a real HTTP socket,
and migrate wires everything into the public contract.
"""

PACKAGE_VERSION = "3.0.0"
INDEX_FORMAT = "segment-bundle"
TOKENIZER_V1 = "tok-v1"
TOKENIZER_V2 = "tok-v2"
SYNONYMS_VERSION_V1 = 1
SYNONYMS_VERSION_V2 = 2
CACHE_NAMESPACE_V1 = "v1"
CACHE_NAMESPACE_V2 = "v2"

MODULES = (
    "fixtures",
    "tokenizer",
    "inverted_index_v1",
    "inverted_index_v2",
    "bm25_ranker",
    "feature_store",
    "alias_router",
    "dual_indexer",
    "backfill_scanner",
    "drift_verifier",
    "query_api",
    "storage_adapter",
    "db_client",
    "cache_client",
    "http_service",
    "migrate",
)

__all__ = [
    "PACKAGE_VERSION",
    "INDEX_FORMAT",
    "TOKENIZER_V1",
    "TOKENIZER_V2",
    "SYNONYMS_VERSION_V1",
    "SYNONYMS_VERSION_V2",
    "CACHE_NAMESPACE_V1",
    "CACHE_NAMESPACE_V2",
    "MODULES",
]

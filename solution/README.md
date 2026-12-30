# Repair strategies

Two independently written strategies repair the drifted migration
system, and both pass the full grading suite from a clean copy of
the starting workspace.

1. Reference strategy, installed by `bash solution/solve.sh` and
   recorded in `reference.patch`: repair the incremental pipeline
   in place. Token cleanup order, live-document ordering, scanner
   batch advance, staged record length, delete propagation,
   posting term frequencies, live-only statistics, segment
   partitioning, canonical checksum, strict verification, BM25
   constants and tie-breaking, feature scaling and cosine norms,
   shadow comparison normalization, alias cache invalidation and
   the query cache namespace are each fixed in the module that
   owns the definition.
2. Alternative strategy, installed by `ALT=1 bash solution/solve.sh`
   and recorded in `alt_impl.patch`: bypass the incremental
   pipeline with a clean-room rebuild. A new `rebuild.py` groups
   live documents once and derives postings, statistics, columns,
   feature rows and segments from that grouping, never reading the
   stale statistics, segment layout or cache. The migrate and
   query facades are rewired to the rebuild so writes and reads
   share one definition.

The verification entrypoint applies each patch to a clean starting
copy, installs each strategy through `solve.sh` in an isolated
directory, and runs the full suite against both. In the compose
stack the same patches are applied before the api image is built,
so the live Postgres, Redis and HTTP checks exercise whichever
strategy is installed through the injected entrypoint callbacks.

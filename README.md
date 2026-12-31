# Search Reindex Sandbox

Single-command offline container build and clean-room execution path:

```bash
docker compose build --no-cache && docker compose run --rm verify
```

Once the pinned images are present on the host, the stack runs on
an internal bridge network with no published ports and no route
outside the host. The application image installs the pinned real
drivers from `requirements.lock` and packages only the starting
business source, the database init script, the fixtures and
`instruction.md`. Grading material, solution material, checkpoints
and audit artifacts are excluded by `.dockerignore` and are never
copied into the image. Postgres 16.4 and Redis 7.2 run as real
services beside the application, the api service serves real HTTP
with a live health probe, the solve service mounts only the
starting workspace, and the verify service runs the full suite
including live integration checks against the real database,
cache and HTTP endpoints. Clean teardown after acceptance,
volumes included:

```bash
docker compose down -v --remove-orphans
```

Host-side verification without a container daemon replays the
same code paths in isolated workspace copies and records honestly
whether a daemon was available instead of claiming a container
build:

```bash
bash verification/run_all.sh
```

## Scenario

A search platform must migrate an old inverted-index segment bundle
to a new layout while recommendation recall features move with it.
The v1 bundle couples five definitions that must change together:
tokenizer version, synonym graph version, document id space, BM25
corpus statistics, and the query cache namespace. Tombstoned
documents still sit in the old segments, the stored statistics
count them, and cached answers are keyed to the old namespace.
Migrating only the version field leaves ranking silently drifted,
which is the failure this task is built to expose.

The starting workspace is a complete migration system split across
eighteen modules, and it runs end to end, but coupled v1 habits
remain inside it: token cleanup, batch scanning, staged record
lengths, statistics assembly, feature scaling, ranking constants,
shadow comparison and cache handling each drift in a way that
contaminates the modules downstream. The solver repairs the system
so live documents are remapped to contiguous ids in old-id order,
tokens are normalized under the v2 synonym graph, postings and
document frequencies are rebuilt from live documents only,
columnar document values stay aligned with the new id space,
recommendation feature rows follow the id map and are
L2-normalized, every v1 cache entry is invalidated, and a checksum
stamps the canonical v2 payload. Cutover is allowed only after
shadow comparison shows identical live result sets for replayed
queries, and rollback returns serving to the v1 bundle with an
empty cache. The repaired bundle is persisted into live Postgres
through pg8000, search answers are cached in live Redis through
redis-py under the v2 namespace, and both are served over a real
ThreadingHTTPServer socket whose callbacks resolve the public
migration facade at call time.

## Layout

1. `task.yaml` and `instruction.md` define the Harbor task contract.
2. `Dockerfile`, `docker-compose.yml`, `requirements.lock`,
   `db/init/001_schema.sql` and `fixtures/` pin the offline
   runtime: Python 3.12.7 slim for the application,
   postgres:16.4-alpine for the bundle store, redis:7.2.4-alpine
   for the query cache, pg8000 1.31.2 and redis-py 5.2.1 as the
   only direct Python drivers.
3. `workspace/` is the initial solver workspace: deterministic
   synthetic fixtures plus the drifted migration system across
   tokenizer, index builders, scanner, dual indexer, ranker,
   feature store, drift verifier, alias router, query facade,
   storage adapter, live database and cache clients, and the HTTP
   service modules.
4. `solution/` holds two independently written repair strategies
   as patches against the starting workspace, plus `solve.sh`,
   which applies the reference patch by default and the
   alternative patch when `ALT=1` is set.
5. `tests/` grades public behavior and live infrastructure
   behavior, and never imports a reference implementation.
6. `milestones/` and `checkpoints/` record the M1 to M4 dependency
   chain and cumulative grading gates of 13, 28, 42 and 51 checks,
   with the six live integration checks bringing the full compose
   suite to 57.
7. `verification/` is the audit directory: `run_all.sh` replays
   the starting state, both repair strategies from clean copies
   through their patches and through `solve.sh`, negative
   controls, real mutation testing, checkpoint replay, the SPDX
   scan, the environment and style scans, and the checksum
   manifest, writing real logs beside itself.
8. `spdx_inventory.json` and `LICENSE_AND_PROVENANCE.md` declare
   every direct and transitive dependency and its licence.

## Resource envelope

The seeded bundle holds 480 synthetic documents in 8 segments with
120 replay queries. Grading also builds a 3,000 document bundle and
300 held-out queries generated from seeds that do not appear in
the task statement. The stack runs inside an internal network
with no external API, no paid service, and no real customer data
at any point. Database and cache connections open only when
`PGHOST` and `REDIS_HOST` are configured, and every connection
closes in a finally block.

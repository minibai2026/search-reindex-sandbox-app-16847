# Search Reindex Sandbox

Single-command offline container build and clean-room execution path:

```bash
docker compose build --no-cache && docker compose run --rm sandbox
```

Once the pinned images are present on the host, the stack runs on an
internal network with no published ports and no route outside the
host. The sandbox image contains only `instruction.md` and the
starting workspace, fixtures included, runs with a read-only root
filesystem, all Linux capabilities dropped, and a non-root user.
Grading tests, solution material, checkpoints and verification
artifacts are excluded by `.dockerignore` and are never copied into
the solve image. Postgres and Redis run as real services beside the
sandbox: Postgres initialises the bundle schema from
`environment/db/init/`, and Redis serves the version-namespaced
query cache keyspace from `environment/cache/redis.conf`. Clean
teardown after acceptance, volumes included:

```bash
docker compose down -v --remove-orphans
```

Host-side verification without a container daemon uses the same code
path through the standard library only, and records honestly whether
a daemon was available instead of claiming a container build:

```bash
bash verification/run_all.sh
```

## Scenario

A search platform must migrate an old inverted-index segment bundle to
a new layout while recommendation recall features move with it. The v1
bundle couples five definitions that must change together: tokenizer
version, synonym graph version, document id space, BM25 corpus
statistics, and the query cache namespace. Tombstoned documents still
sit in the old segments, the stored statistics count them, and cached
answers are keyed to the old namespace. Migrating only the version
field leaves ranking silently drifted, which is the failure this task
is built to expose.

The starting workspace is a complete migration system split across
fifteen modules, and it runs end to end, but coupled v1 habits remain
inside it: token cleanup, batch scanning, staged record lengths,
statistics assembly, feature scaling, ranking constants, shadow
comparison and cache handling each drift in a way that contaminates
the modules downstream. The solver repairs the system so live
documents are remapped to contiguous ids in old-id order, tokens are
normalized under the v2 synonym graph, postings and document
frequencies are rebuilt from live documents only, columnar document
values stay aligned with the new id space, recommendation feature
rows follow the id map and are L2-normalized, every v1 cache entry is
invalidated, and a checksum stamps the canonical v2 payload. Cutover
is allowed only after shadow comparison shows identical live result
sets for replayed queries, and rollback returns serving to the v1
bundle with an empty cache.

## Layout

1. `task.yaml` and `instruction.md` define the Harbor task contract.
2. `Dockerfile`, `docker-compose.yml` and `environment/` pin the
   offline runtime: Python 3.12.7 slim for the sandbox,
   postgres:16-alpine for the bundle store, redis:7.2-alpine for the
   query cache, init scripts for the schema and seed rows, and no
   third-party Python packages anywhere.
3. `workspace/` is the initial solver workspace: deterministic
   synthetic fixtures plus the drifted migration system across
   tokenizer, index builders, scanner, dual indexer, ranker, feature
   store, drift verifier, alias router, query facade and storage
   adapter modules.
4. `solution/` holds two independently written repair strategies,
   their patches against the starting workspace, and `solve.sh`,
   which installs the reference strategy by default and the
   alternative strategy when `ALT=1` is set.
5. `tests/` grades public behavior only and never imports a reference.
6. `milestones/` and `checkpoints/` record the M1 to M4 dependency
   chain and cumulative grading gates of 13, 28, 42 and 50 checks.
7. `verification/` is the audit directory: `run_all.sh` replays the
   starting state, both repair strategies from clean copies through
   their patches and through `solve.sh`, negative controls, real
   mutation testing, checkpoint replay, the isolated trial, the SPDX
   scan, the environment and style scans, and the checksum manifest,
   writing real logs beside itself.

## Resource envelope

The seeded bundle holds 480 synthetic documents in 8 segments with 120
replay queries. Grading also builds a 3,000 document bundle and 300
held-out queries generated from seeds that do not appear in the task
statement. Everything runs inside 2 vCPU and 4 GB RAM for the sandbox
service with the Python standard library alone, no external API, no
paid service, and no real customer data at any point. Migration code
opens no file or network connection; the database and cache services
are the persistence and cache planes the storage adapter mirrors, not
a grading dependency.

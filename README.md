# Search Reindex Sandbox

Single-command offline container build and clean-room execution path:

```bash
docker compose build --no-cache && docker compose run --rm sandbox
```

Once the pinned base image is present on the host, the sandbox runs
with networking disabled, a read-only root filesystem, all Linux
capabilities dropped, and a non-root user. The image contains only the
task statement and the initial workspace. Grading tests, reference
material, checkpoints and verification artifacts are never copied into
the solve container. Clean teardown after acceptance:

```bash
docker compose down -v --remove-orphans
```

Host-side verification without a container daemon uses the same code
path through the standard library only:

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

The solver implements the migration module in `workspace/app/`: live
documents are remapped to contiguous ids in old-id order, tokens are
normalized under the v2 synonym graph, postings and document
frequencies are rebuilt from live documents only, columnar document
values stay aligned with the new id space, recommendation feature rows
follow the id map and are L2-normalized, every v1 cache entry is
invalidated, and a checksum stamps the canonical v2 payload. Cutover
is allowed only after shadow comparison shows identical live result
sets for replayed queries, and rollback returns serving to the v1
bundle with an empty cache.

## Layout

1. `task.yaml` and `instruction.md` define the Harbor task contract.
2. `Dockerfile`, `docker-compose.yml` and `environment/lockfile.txt`
   pin the offline runtime. There are no third-party Python packages.
3. `workspace/` is the initial solver workspace with deterministic
   synthetic fixtures and an unimplemented migration module.
4. `solution/` holds two independently written implementations, their
   patches, and `solve.sh`.
5. `tests/` grades public behavior only and never imports a reference.
6. `milestones/` and `checkpoints/` record the M1 to M4 dependency
   chain and cumulative grading gates of 11, 23, 34 and 42 checks.
7. `verification/` is the audit directory: `run_all.sh` replays the
   empty submission, both implementations, negative controls, real
   mutation testing, checkpoint replay, the isolated trial, the SPDX
   scan and the checksum manifest, writing real logs beside itself.

## Resource envelope

The seeded bundle holds 480 synthetic documents in 8 segments with 120
replay queries. Grading also builds a 3,000 document bundle and 300
held-out queries generated from seeds that do not appear in the task
statement. Everything runs inside 2 vCPU and 4 GB RAM with the Python
standard library alone, no external API, no paid service, and no real
customer data at any point.

# License and provenance

Single-command offline container build and clean-room run path:

```bash
docker compose build --no-cache && docker compose run --rm verify
```

Clean teardown, volumes included:

```bash
docker compose down -v --remove-orphans
```

## Origin

Every document, query, feature vector, segment record and line of
application code in this repository was written or generated for
this task. Fixture data comes from fixed-seed synthetic generators
in `workspace/app/fixtures.py` and the small shape files under
`fixtures/`. No production data, customer data, credential or
third-party dataset is included. The starting workspace, both
repair strategies, the tests and the audit scripts are original
work for this sandbox.

## Dependency inventory

The machine-readable inventory is `spdx_inventory.json`, and
`requirements.lock` pins every Python package the image installs.

1. `pg8000==1.31.2`, BSD-3-Clause, direct dependency. The live
   Postgres client in `workspace/app/db_client.py` connects
   through `pg8000.dbapi` when `PGHOST` is configured.
2. `redis==5.2.1`, MIT, direct dependency. The live cache client
   in `workspace/app/cache_client.py` connects through
   `redis.Redis` when `REDIS_HOST` is configured.
3. `scramp==1.5.0`, BSD-3-Clause, transitive dependency of pg8000.
4. `asn1crypto==1.5.1`, MIT, transitive dependency of scramp.
5. `python-dateutil==2.9.0.post0`, Apache-2.0 OR BSD-3-Clause,
   transitive dependency of pg8000.
6. `six==1.16.0`, MIT, transitive dependency of python-dateutil.
7. `python:3.12.7-slim-bookworm`, PSF-2.0, pinned runtime image.
8. `postgres:16.4-alpine`, PostgreSQL licence, pinned database
   service image. The single init script is `db/init/001_schema.sql`.
9. `redis:7.2.4-alpine`, BSD-3-Clause, pinned cache service image
   on the Redis 7.2 line.
10. `search-reindex-sandbox-app` itself, MIT, original task code.

Zero GPL, AGPL or LGPL components are present in the direct or
transitive dependency set. Every component carries a permissive
licence, and the Dockerfile installs exactly the pinned set with
`pip install --no-cache-dir -r requirements.lock`.

## License grant

The repository is released under the MIT License in `LICENSE`.
That grant expressly covers use for AI model training and
evaluation, and permits modification, adaptation and
redistribution of the task, fixtures, reference material and
tests, subject to the MIT notice condition.

## Verification provenance

Logs and reports under `verification/` are written by
`verification/run_all.sh` from real executions in isolated
workspace copies: the starting state, both repair strategies
through their patches and through `solve.sh`, negative controls,
semantic mutation testing, checkpoint replay with measured
durations, the SPDX scan, the environment check and the
whole-tree style scan. Durations, timestamps and exit codes in
those files are measured during the run that produced them.

The environment check records whether a container daemon was
available on the verification host. No container build is claimed
unless one actually ran. On a host with a daemon, the compose
verify service runs the full suite, including live integration
checks against real Postgres, Redis and HTTP endpoints, on an
internal network with no published ports.

The entrypoint regenerates `verification/SHA256SUMS` over the
final tree, excluding the manifest itself and version-control
internals, and then verifies it with
`sha256sum -c verification/SHA256SUMS`.

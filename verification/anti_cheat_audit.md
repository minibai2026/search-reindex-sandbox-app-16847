# Anti-cheating audit

Checks executed by verification/run_all.sh in this run:

1. Grading tests import only the public workspace API and
   never a reference module. The application image copies
   neither grading material, solution material, checkpoints
   nor audit artifacts, and .dockerignore excludes the same
   material from the build context.
2. AntiCheatTests scan every workspace module for grading
   paths, hardcoded fixture identifiers, imports outside
   the standard library minus a banned set plus the pinned
   pg8000 and redis drivers, and dynamic-code access. The
   live driver, HTTP server and finally-close shapes are
   asserted directly.
3. LiveIntegrationTests verify real Postgres rows, Redis
   keys and TTL values, and HTTP responses inside the
   compose verify service with REQUIRE_LIVE_INFRA=1.
4. Held-out bundles and queries use seeds absent from the
   task statement, so memorized rankings cannot pass the
   scale gate.
5. Secret-pattern scan over workspace, solution, tests, db
   and fixtures: no hits.
6. Negative controls rejected by the suite in this run:

   keep-tombstones exit_code=1 tests_run=57
   reuse-stale-df exit_code=1 tests_run=57
   skip-cache-invalidation exit_code=1 tests_run=57
   rank-by-id-only exit_code=1 tests_run=57
   skip-synonym-normalization exit_code=1 tests_run=57

All fixture data is synthetic and generated from fixed seeds.
No real customer data, credential or personal data is present.

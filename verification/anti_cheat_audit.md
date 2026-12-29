# Anti-cheating audit

Checks executed by verification/run_all.sh in this run:

1. Grading tests import only the public workspace API and never
   a reference module. The solve image copies neither tests,
   solution material, checkpoints nor verification artifacts.
2. AntiCheatTests scan the submitted module for grading paths,
   hardcoded fixture identifiers, non-stdlib or network
   imports, and file or dynamic-code access.
3. Held-out bundles and queries use seeds absent from the task
   statement, so memorized rankings cannot pass the scale gate.
4. Secret-pattern scan over workspace, solution and tests: no hits.
5. Negative controls rejected by the suite in this run:

   keep-tombstones exit_code=1 tests_run=42
   reuse-stale-df exit_code=1 tests_run=42
   skip-cache-invalidation exit_code=1 tests_run=42
   rank-by-id-only exit_code=1 tests_run=42
   skip-synonym-normalization exit_code=1 tests_run=42

All fixture data is synthetic and generated from fixed seeds.
No real customer data, credential or personal data is present.

# Checkpoint M1

Scope: v2 schema, tombstone removal, id remap, column alignment.

Cumulative grading gate: 11 of 42 checks. Replay from the repository root with `python3 -m unittest tests.test_outputs.SchemaTests -v` after installing an implementation into `workspace/app/migrate.py`. The verification entrypoint replays all four checkpoints in order against the reference implementation and records the outcome in `verification/milestones_report.json`.

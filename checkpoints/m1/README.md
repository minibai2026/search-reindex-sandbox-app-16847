# Checkpoint M1

Scope: v2 schema, tombstone removal, id remap, column alignment, empty and fully tombstoned bundles.

Cumulative grading gate: 13 of 50 checks. Replay from the repository root with `python3 -m unittest tests.test_outputs.SchemaTests -v` after installing a repair strategy into `workspace/app/`. The verification entrypoint replays all four checkpoints in order against the reference strategy, records measured duration, test count and exit code in `checkpoint.json` beside this file and in `milestones/trace.jsonl`, and summarises the run in `verification/milestones_report.json`.

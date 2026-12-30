# Checkpoint M3

Scope: recommendation, shadow compare, cache keys, cutover and rollback state handling.

Cumulative grading gate: 42 of 50 checks. Replay from the repository root with `python3 -m unittest tests.test_outputs.RecommendCutoverTests -v` after installing a repair strategy into `workspace/app/`. The verification entrypoint replays all four checkpoints in order against the reference strategy, records measured duration, test count and exit code in `checkpoint.json` beside this file and in `milestones/trace.jsonl`, and summarises the run in `verification/milestones_report.json`.

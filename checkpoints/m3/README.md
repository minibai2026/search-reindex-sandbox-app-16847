# Checkpoint M3

Scope: recommendation, shadow compare, cache, cutover, rollback.

Cumulative grading gate: 34 of 42 checks. Replay from the repository root with `python3 -m unittest tests.test_outputs.RecommendCutoverTests -v` after installing an implementation into `workspace/app/migrate.py`. The verification entrypoint replays all four checkpoints in order against the reference implementation and records the outcome in `verification/milestones_report.json`.

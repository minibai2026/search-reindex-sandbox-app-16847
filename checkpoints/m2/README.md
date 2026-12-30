# Checkpoint M2

Scope: live-only statistics, canonical checksum, strict verification, BM25 formula, ties and blank queries.

Cumulative grading gate: 28 of 50 checks. Replay from the repository root with `python3 -m unittest tests.test_outputs.StatsSearchTests -v` after installing a repair strategy into `workspace/app/`. The verification entrypoint replays all four checkpoints in order against the reference strategy, records measured duration, test count and exit code in `checkpoint.json` beside this file and in `milestones/trace.jsonl`, and summarises the run in `verification/milestones_report.json`.

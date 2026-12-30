# Checkpoint M4

Scope: seeded scale, held-out replay, anti-cheating isolation across every workspace module.

Cumulative grading gate: 50 of 50 checks. Replay from the repository root with `python3 -m unittest tests.test_outputs.ScaleTests tests.test_anti_cheat.AntiCheatTests -v` after installing a repair strategy into `workspace/app/`. The verification entrypoint replays all four checkpoints in order against the reference strategy, records measured duration, test count and exit code in `checkpoint.json` beside this file and in `milestones/trace.jsonl`, and summarises the run in `verification/milestones_report.json`.

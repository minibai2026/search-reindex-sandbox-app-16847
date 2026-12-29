# Checkpoint M4

Scope: seeded scale, held-out replay, anti-cheating isolation.

Cumulative grading gate: 42 of 42 checks. Replay from the repository root with `python3 -m unittest tests.test_outputs.ScaleTests tests.test_anti_cheat.AntiCheatTests -v` after installing an implementation into `workspace/app/migrate.py`. The verification entrypoint replays all four checkpoints in order against the reference implementation and records the outcome in `verification/milestones_report.json`.

# Checkpoint M3

Cumulative grading gate: 42 of 51 offline checks, with six live
integration checks completing the 57-check compose suite. Replay
from the repository root with `sh checkpoints/m3/verify.sh`
after installing a repair strategy into `workspace/app/`. The
script sets `PYTHONDONTWRITEBYTECODE=1`, runs `python3 -B`, writes
output to a temporary file, and exits nonzero when the gate fails,
so the worktree stays clean. The verification entrypoint replays
all four checkpoints in order against the reference strategy and
records measured duration, test count and exit code in
`checkpoint.json` beside this file.

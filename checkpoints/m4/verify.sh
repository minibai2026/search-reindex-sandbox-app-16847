#!/bin/sh
# Replay the M4 checkpoint gate without dirtying the worktree.
# Output goes to a temporary file first so the exit code of the
# test run is judged directly and never swallowed by a pipe.
set -u
export PYTHONDONTWRITEBYTECODE=1
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
OUT="$(mktemp)"
trap 'rm -f "$OUT"' EXIT INT TERM
python3 -B -m unittest tests.test_outputs.ScaleTests tests.test_anti_cheat.AntiCheatTests -v >"$OUT" 2>&1
CODE=$?
tail -n 20 "$OUT"
if [ "$CODE" -ne 0 ]; then
  echo "M4 checkpoint FAILED with exit code $CODE"
  exit 1
fi
echo "M4 checkpoint passed, cumulative gate 51 checks"

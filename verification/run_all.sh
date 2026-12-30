#!/usr/bin/env bash
# Single verification entrypoint. Replays every variant in isolated
# workspace copies, then verifies the regenerated checksum manifest.
# Container path: docker compose build --no-cache && docker compose run --rm verify
# Teardown path: docker compose down -v --remove-orphans
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONDONTWRITEBYTECODE=1
python3 -B verification/run_checks.py
sha256sum -c verification/SHA256SUMS
echo "verification complete: all gates passed"

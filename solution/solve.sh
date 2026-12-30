#!/usr/bin/env bash
# Install one repair strategy into the workspace. Offline and
# idempotent: plain file copies, no package manager, no network.
# Default installs the reference strategy, which repairs the
# incremental pipeline in place. ALT=1 installs the alternative
# strategy, which bypasses that pipeline with a clean-room rebuild.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ "${ALT:-0}" = "1" ]; then
  VARIANT="alt"
else
  VARIANT="reference"
  rm -f "$ROOT/workspace/app/rebuild.py"
fi
cp "$ROOT/solution/$VARIANT/app/"*.py "$ROOT/workspace/app/"
echo "$VARIANT migration installed into workspace/app/"

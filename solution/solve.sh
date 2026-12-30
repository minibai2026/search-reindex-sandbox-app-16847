#!/usr/bin/env bash
# Install one repair strategy into the workspace by applying its
# patch to the starting source. Default installs the reference
# strategy, which repairs the incremental pipeline in place.
# ALT=1 installs the alternative strategy, which bypasses that
# pipeline with a clean-room rebuild. The live Postgres, Redis
# and HTTP modules are part of the starting source and are shared
# by both strategies through the public migration facade.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [ "${ALT:-0}" = "1" ]; then
  PATCH="solution/alt_impl.patch"
  VARIANT="alternative"
else
  PATCH="solution/reference.patch"
  VARIANT="reference"
fi
git apply --check "$PATCH"
git apply "$PATCH"
echo "$VARIANT migration installed into workspace/app/"

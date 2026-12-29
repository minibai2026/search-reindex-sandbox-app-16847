#!/usr/bin/env bash
# Install the reference migration into the workspace. Offline and
# idempotent: a plain file copy, no package manager, no network.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cp "$ROOT/solution/reference/migrate.py" "$ROOT/workspace/app/migrate.py"
echo "reference migration installed into workspace/app/migrate.py"

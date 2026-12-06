#!/usr/bin/env bash
# Build a distribution tarball + manifest.json for the panel updater.
# usage: bash scripts/build.sh ["release notes"]
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$(command -v python3 || command -v python)"
exec "$PY" "$DIR/build.py" "$@"

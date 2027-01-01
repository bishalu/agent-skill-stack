#!/usr/bin/env bash
# Check every upstream out at its pinned commit, then build. Run with --help for the options.
set -euo pipefail
exec python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/sync.py" "$@"

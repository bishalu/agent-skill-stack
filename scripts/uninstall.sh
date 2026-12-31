#!/usr/bin/env bash
# Take this stack out of a Claude config folder and put back what install.sh moved.
#
#   scripts/uninstall.sh --dry-run          say what would be removed, and change nothing
#   scripts/uninstall.sh                    remove it; settings you changed since are kept
#   scripts/uninstall.sh --include-unknown  also remove plugins an older install may have added
#
# It works on $CLAUDE_HOME, else $CLAUDE_CONFIG_DIR, else ~/.claude.
set -euo pipefail
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
G="${CLAUDE_HOME:-${CLAUDE_CONFIG_DIR:-$HOME/.claude}}"
case "${1:-}" in -h|--help) sed -n '2,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;; esac
[ "$G" = "$HOME/.claude" ] || export CLAUDE_CONFIG_DIR="$G"   # `claude plugin` follows this one
exec python3 "$R/scripts/install_record.py" uninstall "$G" "$R" "$@"

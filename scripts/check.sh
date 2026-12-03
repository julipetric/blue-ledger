#!/usr/bin/env sh
# Ledger health gate; see scripts/check.py for the rows it checks.
exec uv run python "$(dirname "$0")/check.py" "$@"

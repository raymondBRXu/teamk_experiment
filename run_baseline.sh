#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

# One batch for all 12 tasks. Caller options can override the defaults.
exec uv run --locked runner.py --baseline-only --output baseline --concurrency 12 "$@"

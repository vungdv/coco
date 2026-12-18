#!/usr/bin/env bash
# Start the Zalo reader after checking its prerequisites. Stop with Ctrl+C.
set -euo pipefail
cd "$(dirname "$0")"

fail() { echo "start.sh: $*" >&2; exit 1; }

command -v uv >/dev/null || fail "uv is not installed (brew install uv)"
command -v playwright-cli >/dev/null || fail "playwright-cli is not installed"
[ -f .env ] || fail ".env is missing: cp .env.example .env and fill it in"
grep -Eq '^SUPABASE_URL=.+' .env || fail "SUPABASE_URL is not set in .env"
grep -Eq '^SUPABASE_API_KEY=.+' .env || fail "SUPABASE_API_KEY is not set in .env"

mkdir -p data
exec uv run zalo-reader

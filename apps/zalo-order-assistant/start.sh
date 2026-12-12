#!/usr/bin/env bash
# Start the Zalo Order Assistant after checking its prerequisites. Stop with Ctrl+C.
set -euo pipefail
cd "$(dirname "$0")"

fail() { echo "start.sh: $*" >&2; exit 1; }

command -v uv >/dev/null || fail "uv is not installed (brew install uv)"
command -v playwright-cli >/dev/null || fail "playwright-cli is not installed (see README, Setup)"
[ -f .env ] || fail ".env is missing: cp .env.example .env and fill it in"
grep -Eq '^SUPABASE_URL=.+' .env || fail "SUPABASE_URL is not set in .env"
grep -Eq '^SUPABASE_API_KEY=.+' .env || fail "SUPABASE_API_KEY is not set in .env"

env_value() { grep -E "^$1=" .env | tail -n1 | cut -d= -f2- | sed 's/[[:space:]]*#.*$//' | tr -d ' "' || true; }

provider=$(env_value LLM_PROVIDER); provider=${provider:-ollama}
voice=$(env_value VOICE_COMMANDS)
case "$provider" in
  ollama) ;;
  cloudflare)
    [ -n "$(env_value CLOUDFLARE_ACCOUNT_ID)" ] || fail "CLOUDFLARE_ACCOUNT_ID is not set in .env (LLM_PROVIDER=cloudflare)"
    [ -n "$(env_value CLOUDFLARE_API_TOKEN)" ] || fail "CLOUDFLARE_API_TOKEN is not set in .env (LLM_PROVIDER=cloudflare)"
    ;;
  *) fail "LLM_PROVIDER must be ollama or cloudflare, got $provider" ;;
esac

# Ollama is needed for Zalo messages with the local provider, and for spoken commands whatever the provider
if [ "$provider" = ollama ] || [ "$voice" = 1 ]; then
  ollama_url=$(env_value OLLAMA_URL)
  ollama_url=${ollama_url:-http://localhost:11434}
  curl -fsS -m 3 "$ollama_url/api/tags" >/dev/null || fail "Ollama is not reachable at $ollama_url (start Ollama)"
fi

mkdir -p data
exec uv run zalo-order-assistant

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

# Last value of KEY in .env: single or double quotes, spaces and a trailing " # comment" removed.
env_value() {
  grep -E "^$1=" .env | tail -n 1 | cut -d= -f2- | sed -E 's/[[:space:]]+#.*$//' | tr -d "' \"" || true
}

# A use needs the local provider unless it is routed to the hosted one. Anything else (including a typo) is left
# to the Assistant, which refuses to start and names the setting.
uses_local() { case "$(echo "${1:-ollama}" | tr '[:upper:]' '[:lower:]')" in ollama) return 0 ;; *) return 1 ;; esac; }

zalo_provider=$(env_value LLM_PROVIDER)
voice_provider=$(env_value VOICE_LLM_PROVIDER)
voice_on=$(echo "$(env_value VOICE_COMMANDS)" | tr '[:upper:]' '[:lower:]')
need_local=no
uses_local "$zalo_provider" && need_local=yes
case "$voice_on" in
  1 | true | yes | on)
    uses_local "$voice_provider" && need_local=yes # voice is local unless VOICE_LLM_PROVIDER says otherwise
    ;;
esac

if [ "$need_local" = yes ]; then
  ollama_url=$(env_value OLLAMA_URL)
  ollama_url=${ollama_url:-http://localhost:11434}
  curl -fsS -m 3 "$ollama_url/api/tags" >/dev/null || fail "Ollama is not reachable at $ollama_url (start Ollama)"
fi

mkdir -p data
exec uv run zalo-order-assistant

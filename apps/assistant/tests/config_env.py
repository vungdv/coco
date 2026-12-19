"""Environments for `Config.from_env` in the entry point's tests: the required settings."""

from __future__ import annotations

ENV = {"SUPABASE_URL": "http://127.0.0.1:9/", "SUPABASE_API_KEY": "sk-live-VERY-SECRET"}


def env(**extra) -> dict[str, str]:
    return ENV | extra


CLOUDFLARE_ENV = {
    "LLM_PROVIDER": "cloudflare",
    "CLOUDFLARE_ACCOUNT_ID": "acct-1",
    "CLOUDFLARE_API_TOKEN": "cf-TOKEN-1234",
}

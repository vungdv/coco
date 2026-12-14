"""Environments for `Config.from_env` in the entry point's tests: the required settings and paths in a test folder."""

from __future__ import annotations

from pathlib import Path

ENV = {"SUPABASE_URL": "http://127.0.0.1:9/", "SUPABASE_API_KEY": "sk-live-VERY-SECRET"}


def env(tmp_path: Path, **extra) -> dict[str, str]:
    paths = {
        "AUDIT_DB_PATH": str(tmp_path / "audit.db"),
        "STATE_DB_PATH": str(tmp_path / "acked.db"),
        "QUEUE_DB_PATH": str(tmp_path / "intake.db"),
    }
    return ENV | paths | extra


CLOUDFLARE_ENV = {
    "LLM_PROVIDER": "cloudflare",
    "CLOUDFLARE_ACCOUNT_ID": "acct-1",
    "CLOUDFLARE_API_TOKEN": "cf-TOKEN-1234",
}

VOICE_ON = {"VOICE_COMMANDS": "1"}

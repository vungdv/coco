"""T6: configuration."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from assistant.config import Config, PipelineConfig, env_bool
from tests.config_env import CLOUDFLARE_ENV, env


def test_defaults_match_the_spec(tmp_path):
    c = Config.from_env(env(tmp_path))
    assert (c.pipeline.max_attempts, c.pipeline.retry_max_backoff_seconds, c.pipeline.include_own_messages) == (
        5,
        60.0,
        False,
    )
    assert (c.reader.zalo_chat, c.reader.backfill_time, c.reader.poll_interval_seconds) == ("", timedelta(hours=1), 2.0)
    assert (c.zalo.ollama_url, c.zalo.ollama_model, c.zalo.timeout_seconds) == (
        "http://localhost:11434",
        "qwen2.5:7b-instruct",
        20.0,
    )
    assert c.zalo.max_days_ahead == 31 and c.publisher.supabase_url == "http://127.0.0.1:9"
    assert "VERY-SECRET" not in repr(c)
    assert PipelineConfig().queue_db_path == Path("./data/intake.db")


def test_overrides(tmp_path):
    c = Config.from_env(
        env(
            tmp_path,
            MAX_ATTEMPTS="3",
            INCLUDE_OWN_MESSAGES="true",
            ZALO_CHAT="Bếp",
            MAX_DAYS_AHEAD="14",
            RETRY_MAX_BACKOFF_SECONDS="30",
        )
    )
    assert (c.pipeline.max_attempts, c.pipeline.include_own_messages, c.reader.zalo_chat) == (3, True, "Bếp")
    assert (c.zalo.max_days_ahead, c.pipeline.retry_max_backoff_seconds) == (14, 30.0)


def test_supabase_settings_are_required():
    with pytest.raises(ValueError, match="SUPABASE_URL"):
        Config.from_env({})


@pytest.mark.parametrize("v,b", [("true", True), ("1", True), ("no", False), ("", False), (None, False)])
def test_env_bool(v, b):
    assert env_bool(v, False) is b


def test_bad_values_are_rejected():
    with pytest.raises(ValueError):
        env_bool("maybe", False)
    with pytest.raises(ValueError):
        PipelineConfig.from_env({"MAX_ATTEMPTS": "0"})


def test_given_no_provider_then_the_local_model_is_used(tmp_path):  # 9.2
    c = Config.from_env(env(tmp_path))
    assert (c.zalo.provider, c.zalo.model) == ("ollama", "qwen2.5:7b-instruct")
    assert c.secrets == ["sk-live-VERY-SECRET"]


def test_given_hosted_provider_then_its_token_is_a_secret_and_hidden_from_repr(tmp_path):  # 9.1, 9.10
    c = Config.from_env(env(tmp_path, **CLOUDFLARE_ENV))
    assert c.zalo.provider == "cloudflare" and c.zalo.model.startswith("@cf/")
    assert "cf-TOKEN-1234" in c.secrets and "cf-TOKEN-1234" not in repr(c)


def test_given_an_unknown_provider_then_start_fails_naming_the_setting(tmp_path):  # 9.3
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        Config.from_env(env(tmp_path, LLM_PROVIDER="openai"))


@pytest.mark.parametrize("missing", ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"])
def test_given_hosted_provider_without_credentials_then_start_fails_naming_it(tmp_path, missing):  # 9.4
    with pytest.raises(ValueError, match=missing):
        Config.from_env(env(tmp_path, **(CLOUDFLARE_ENV | {missing: ""})))


def test_given_voice_models_then_voice_settings_win_over_zalo_ones(tmp_path):
    c = Config.from_env(
        env(
            tmp_path,
            **CLOUDFLARE_ENV,
            VOICE_LLM_PROVIDER="cloudflare",
            VOICE_CLOUDFLARE_MODEL="@cf/v",
            CLOUDFLARE_MODEL="@cf/z",
            VOICE_OLLAMA_MODEL="v7",
            OLLAMA_MODEL="z7",
            VOICE_LLM_TIMEOUT_SECONDS="9",
        )
    )
    assert (c.voice.model, c.zalo.model, c.voice.llm_timeout_seconds) == ("@cf/v", "@cf/z", 9.0)


def test_given_an_unknown_voice_provider_then_start_fails_naming_the_setting(tmp_path):  # voice 9.3
    with pytest.raises(ValueError, match="VOICE_LLM_PROVIDER"):
        Config.from_env(env(tmp_path, VOICE_LLM_PROVIDER="openai"))


@pytest.mark.parametrize("missing", ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"])
def test_given_voice_hosted_without_credentials_then_start_fails_naming_it(tmp_path, missing):  # voice 9.3
    with pytest.raises(ValueError, match=missing):
        Config.from_env(env(tmp_path, VOICE_LLM_PROVIDER="cloudflare", **(CLOUDFLARE_ENV | {missing: ""})))


def test_given_no_queue_backend_then_the_queue_is_the_sqlite_file(tmp_path):
    """Risk: a shop that did not ask for Supabase starts using it, and its waiting messages are left behind."""
    assert Config.from_env(env(tmp_path)).pipeline.queue_backend == "sqlite"


def test_given_queue_backend_supabase_then_it_is_chosen_and_an_unknown_one_is_refused(tmp_path):
    assert Config.from_env(env(tmp_path, QUEUE_BACKEND="Supabase")).pipeline.queue_backend == "supabase"
    with pytest.raises(ValueError, match="QUEUE_BACKEND"):
        Config.from_env(env(tmp_path, QUEUE_BACKEND="kafka"))

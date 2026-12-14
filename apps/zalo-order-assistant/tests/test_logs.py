"""T6: secret redaction."""

from __future__ import annotations

import io
import logging

from tests.config_env import CLOUDFLARE_ENV, VOICE_ON, env
from zalo_order_assistant.config import Config
from zalo_order_assistant.logs import RedactSecrets, setup_logging


def test_secrets_are_redacted_from_every_log_line():
    out = io.StringIO()
    handler = setup_logging(["sk-live-VERY-SECRET"], stream=out)
    try:
        logging.getLogger("x").error("key=%s", "sk-live-VERY-SECRET")
        try:
            raise RuntimeError("header x-api-key: sk-live-VERY-SECRET")
        except RuntimeError:
            logging.getLogger("x").exception("boom")
    finally:
        logging.getLogger().removeHandler(handler)
    text = out.getvalue()
    assert "VERY-SECRET" not in text and text.count("***") >= 2


def test_redact_filter_ignores_short_values():
    assert RedactSecrets(["", "ab"]).secrets == []


def test_given_voice_hosted_then_its_token_is_redacted_and_hidden_from_repr(tmp_path):  # voice 9.7
    c = Config.from_env(
        env(tmp_path, VOICE_LLM_PROVIDER="cloudflare", **VOICE_ON, **CLOUDFLARE_ENV | {"LLM_PROVIDER": "ollama"})
    )
    assert c.voice.cloudflare_api_token in c.secrets and "cf-TOKEN-1234" not in repr(c)
    assert len(c.secrets) == len(set(c.secrets))
    out = io.StringIO()
    setup_logging(c.secrets, stream=out)
    logging.getLogger("x").error("boom %s", "cf-TOKEN-1234")
    assert "cf-TOKEN-1234" not in out.getvalue()

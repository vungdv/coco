"""Model adapter contract: both clients keep the ChatModel port (request, status mapping, no secret leak), and
create_chat_model picks the client by provider (spec zalo-intake 9.1-9.9, ADR-0018)."""

from __future__ import annotations

import io
import logging

import pytest
import requests

from zalo_order_assistant.main import setup_logging
from zalo_order_assistant.shared.model_adapter import (
    CloudflareChatModel,
    ModelInvalid,
    ModelSettings,
    ModelTimeout,
    ModelUnavailable,
    OllamaChatModel,
    create_chat_model,
)


class Resp:
    def __init__(self, status, body):
        self.status_code, self.body = status, body

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


class Session:
    def __init__(self, out):
        self.out, self.url, self.sent, self.headers, self.timeout = out, None, None, None, None

    def post(self, url, json, timeout, headers=None):
        self.url, self.sent, self.headers, self.timeout = url, json, headers, timeout
        if isinstance(self.out, Exception):
            raise self.out
        return self.out


TOKEN = "cf-SECRET-TOKEN"


def local(out) -> OllamaChatModel:
    return OllamaChatModel("qwen", "http://o/", 5, session=Session(out))  # type: ignore[arg-type]


def hosted(out) -> CloudflareChatModel:
    return CloudflareChatModel("@cf/m", "acct", TOKEN, 5, session=Session(out))  # type: ignore[arg-type]


def ollama_content(s: str) -> Resp:
    return Resp(200, {"message": {"content": s}})


def cf_content(s: str) -> Resp:
    return Resp(200, {"choices": [{"message": {"content": s}}]})


# --- main scenario ------------------------------------------------------------------------------------------------


def test_given_local_model_when_chat_json_then_json_answer_and_request_shape():
    m = local(ollama_content('{"a": 1}'))
    assert m.chat_json("sys", "usr") == {"a": 1}
    assert m.http.url == "http://o/api/chat"
    assert m.http.timeout == 5
    sent = m.http.sent
    assert (sent["model"], sent["stream"], sent["think"], sent["format"]) == ("qwen", False, False, "json")
    assert sent["options"] == {"temperature": 0}
    assert [x["role"] for x in sent["messages"]] == ["system", "user"]


def test_given_hosted_model_when_chat_json_then_json_answer_and_request_shape():
    m = hosted(cf_content('{"a": 1}'))
    assert m.chat_json("sys", "usr") == {"a": 1}
    assert m.http.url == "https://api.cloudflare.com/client/v4/accounts/acct/ai/v1/chat/completions"
    assert m.http.headers == {"Authorization": f"Bearer {TOKEN}"}
    assert m.http.timeout == 5
    sent = m.http.sent
    assert (sent["model"], sent["temperature"], sent["response_format"]) == ("@cf/m", 0, {"type": "json_object"})
    assert sent["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}]


@pytest.mark.parametrize("make", [local, hosted])
def test_given_a_cap_below_the_configured_timeout_then_the_call_waits_at_most_the_cap(make):
    """Risk: a voice command's model call runs past its deadline (order-intake 3.2). A cap above the configured
    timeout never lengthens it."""
    m = make(ollama_content('{"a": 1}') if make is local else cf_content('{"a": 1}'))
    m.chat_json("sys", "usr", timeout=2.5)
    assert m.http.timeout == 2.5
    m.chat_json("sys", "usr", timeout=50)
    assert m.http.timeout == 5


# --- failure mapping (9.7-9.9) ------------------------------------------------------------------------------------

COMMON = [
    (requests.ConnectionError(), ModelUnavailable),
    (requests.ConnectTimeout(), ModelUnavailable),
    (requests.ReadTimeout(), ModelTimeout),
    (requests.exceptions.ChunkedEncodingError(), ModelTimeout),
    (Resp(404, {}), ModelUnavailable),
    (Resp(500, {}), ModelTimeout),
    (Resp(400, {}), ModelInvalid),
    (Resp(200, {"oops": 1}), ModelInvalid),
    (Resp(200, ValueError()), ModelInvalid),
]


@pytest.mark.parametrize("out,exc", [*COMMON, (ollama_content("not json"), ModelInvalid)])
def test_given_local_failure_then_it_maps_to_one_of_the_three_kinds(out, exc):
    with pytest.raises(exc):
        local(out).chat_json("s", "u")


@pytest.mark.parametrize(
    "out,exc",
    [
        *COMMON,
        (cf_content("not json"), ModelInvalid),
        (Resp(200, {"choices": []}), ModelInvalid),
        (Resp(401, {}), ModelUnavailable),
        (Resp(403, {}), ModelUnavailable),
        (Resp(429, {}), ModelUnavailable),
        (Resp(502, {}), ModelUnavailable),
        (Resp(503, {}), ModelUnavailable),
        (Resp(504, {}), ModelUnavailable),
        (Resp(408, {}), ModelTimeout),
        (Resp(501, {}), ModelTimeout),
        (Resp(422, {}), ModelInvalid),
    ],
)
def test_given_hosted_failure_then_it_maps_to_one_of_the_three_kinds(out, exc):
    with pytest.raises(exc):
        hosted(out).chat_json("s", "u")


LEAKY = [
    Resp(401, {}),
    Resp(500, {}),
    Resp(400, {}),
    requests.ConnectionError(f"bad {TOKEN}"),
    requests.ReadTimeout(f"slow {TOKEN}"),
    requests.exceptions.ChunkedEncodingError(f"cut {TOKEN}"),
]


@pytest.mark.parametrize("out", LEAKY)
def test_given_a_hosted_failure_whose_cause_holds_the_token_then_the_raised_error_does_not(out):  # 9.10
    with pytest.raises((ModelUnavailable, ModelTimeout, ModelInvalid)) as e:
        hosted(out).chat_json("s", "u")
    assert TOKEN not in str(e.value) and TOKEN not in repr(e.value)


def test_given_a_hosted_client_then_its_repr_does_not_show_the_token():
    assert TOKEN not in repr(hosted(cf_content("{}")))


def test_given_a_failing_hosted_call_logged_with_traceback_then_the_token_is_absent_from_the_log_line():  # 9.10
    out = io.StringIO()
    handler = setup_logging([TOKEN], stream=out)
    try:
        try:
            hosted(requests.ConnectionError(f"bad {TOKEN}")).chat_json("s", "u")
        except ModelUnavailable:
            logging.getLogger("x").exception("hosted call failed")
    finally:
        logging.getLogger().removeHandler(handler)
    text = out.getvalue()
    assert "hosted call failed" in text and TOKEN not in text


# --- routing (9.1-9.4) --------------------------------------------------------------------------------------------


def test_create_chat_model_picks_the_client_by_provider():
    assert isinstance(create_chat_model(ModelSettings("ollama", "q", 5)), OllamaChatModel)
    m = create_chat_model(ModelSettings("cloudflare", "@cf/m", 5, cloudflare_account_id="a", cloudflare_api_token="t"))
    assert isinstance(m, CloudflareChatModel)


@pytest.mark.parametrize(
    "settings,match",
    [
        (ModelSettings("openai", "m", 5), "LLM_PROVIDER"),
        (ModelSettings("cloudflare", "m", 5, cloudflare_api_token="t"), "CLOUDFLARE_ACCOUNT_ID"),
        (ModelSettings("cloudflare", "m", 5, cloudflare_account_id="a"), "CLOUDFLARE_API_TOKEN"),
    ],
)
def test_given_bad_settings_then_no_client_is_built_and_the_setting_is_named(settings, match):
    with pytest.raises(ValueError, match=match):
        create_chat_model(settings)


def test_token_is_not_in_settings_repr():
    assert "tok-123" not in repr(ModelSettings("cloudflare", "m", 5, cloudflare_api_token="tok-123"))

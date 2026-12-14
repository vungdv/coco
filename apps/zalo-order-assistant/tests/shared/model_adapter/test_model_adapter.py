"""Model adapter contract (ADR-0018 as amended by ADR-0019 step 3): the runtime asks once, with limits, and maps
every failure to one of the three kinds as before; the request on the wire keeps its shape; nothing private leaks
into errors or spans; and `create_model_runtime` builds the model of the configured provider.

The network is a fake HTTP transport for both providers (the hosted route cannot be reached from the tests); the
agent's own rules run against Pydantic AI's `FunctionModel`. Each test names the risk it protects against.
"""

from __future__ import annotations

import io
import json
import logging
import os
import socket
from typing import Any, Literal

import httpx2
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.exceptions import AgentRunError, ModelAPIError, ModelRequestTimeout, UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.cloudflare import CloudflareChatModel
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel

from zalo_order_assistant.main import setup_logging
from zalo_order_assistant.shared.model_adapter import (
    ModelInvalid,
    ModelQuery,
    ModelRuntime,
    ModelSettings,
    ModelTimeout,
    ModelUnavailable,
    create_model_runtime,
)
from zalo_order_assistant.shared.model_adapter import runtime as runtime_module
from zalo_order_assistant.shared.model_adapter.error_map import to_model_error
from zalo_order_assistant.shared.model_adapter.providers import build_model


class Reply(BaseModel):
    tool: Literal["yes", "no"]
    n: Any = None


ASK = ModelQuery("test", Reply)
TOKEN = "cf-SECRET-TOKEN"
LOCAL = ModelSettings("ollama", "qwen", 5, "http://o/")
HOSTED = ModelSettings("cloudflare", "@cf/m", 5, cloudflare_account_id="acct", cloudflare_api_token=TOKEN)


class Wire:
    """The provider's HTTP endpoint: records each request, then answers with the next reply (a response, a status, or
    an httpx2 transport error to raise)."""

    def __init__(self, *replies: object) -> None:
        self.replies, self.requests = list(replies), []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, type) and issubclass(reply, Exception):
            raise reply(f"boom {TOKEN}", request=request)
        if isinstance(reply, int):
            return httpx2.Response(reply, json={"error": {"message": f"refused {TOKEN} mai 2 phần"}})
        if isinstance(reply, httpx2.Response):
            return reply
        return httpx2.Response(200, json=_completion(str(reply)))

    @property
    def body(self) -> dict:
        return json.loads(self.requests[-1].content)


def _completion(content: str) -> dict:
    return _response({"role": "assistant", "content": content})


def _response(message: dict | None) -> dict:
    choice = None if message is None else {"index": 0, "finish_reason": "stop", "message": message}
    return {"id": "x", "object": "chat.completion", "created": 1, "model": "m", "choices": [choice]}


def body(content: bytes) -> httpx2.Response:
    """A 200 whose body is the given bytes, said to be JSON."""
    return httpx2.Response(200, content=content, headers={"content-type": "application/json"})


def answer(**message: Any) -> httpx2.Response:
    """A 200 completion with the given assistant message fields."""
    return httpx2.Response(200, json=_response({"role": "assistant", **message}))


TOOL_CALL = [{"id": "c1", "type": "function", "function": {"name": "record_order", "arguments": "{}"}}]


def runtime(settings: ModelSettings, wire: Wire, **kw) -> ModelRuntime:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(wire))
    return ModelRuntime(settings, build_model(settings, http_client=client), **kw)


def scripted(*texts: str) -> tuple[FunctionModel, list[AgentInfo]]:
    """A model that answers each request with the next text, and records what the agent offered it."""
    seen: list[AgentInfo] = []
    answers = list(texts)

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(info)
        return ModelResponse(parts=[TextPart(answers.pop(0))])

    return FunctionModel(answer), seen


# --- main scenario --------------------------------------------------------------------------------------------------


def test_given_a_local_model_then_the_answer_is_typed_and_the_request_keeps_its_shape():
    """Risk: the move to the runtime changes what the local model is asked, and so its accuracy (step 3 exit)."""
    wire = Wire('{"tool": "yes", "n": 2}')
    assert runtime(LOCAL, wire).ask(ASK, "the instructions", "the message") == Reply(tool="yes", n=2)
    (request,) = wire.requests
    assert str(request.url) == "http://o/v1/chat/completions"
    body = wire.body
    assert (body["model"], body["temperature"], body["response_format"]) == ("qwen", 0, {"type": "json_object"})
    assert body["messages"] == [
        {"role": "system", "content": "the instructions"},
        {"role": "user", "content": "the message"},
    ]
    assert "tools" not in body and body.get("stream") is False
    # /v1 ignores `think`; this keeps a thinking model (qwen3) from thinking past the timeout, as `think: false` did
    assert body["reasoning_effort"] == "none"


def test_given_a_hosted_model_then_the_answer_is_typed_and_the_request_keeps_its_shape():
    """Risk: the hosted route loses JSON mode or the token on the move (task 15 still to confirm live)."""
    wire = Wire('{"tool": "no"}')
    assert runtime(HOSTED, wire).ask(ASK, "sys", "usr") == Reply(tool="no")
    (request,) = wire.requests
    assert str(request.url) == "https://api.cloudflare.com/client/v4/accounts/acct/ai/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    body = wire.body
    assert (body["model"], body["temperature"], body["response_format"]) == ("@cf/m", 0, {"type": "json_object"})
    assert [m["role"] for m in body["messages"]] == ["system", "user"] and "tools" not in body
    assert "reasoning_effort" not in body  # Ollama's switch only; Workers AI is asked as before


@pytest.mark.parametrize("settings", [LOCAL, HOSTED], ids=["local", "hosted"])
def test_given_a_cap_below_the_configured_timeout_then_the_call_waits_at_most_the_cap(settings):
    """Risk: a voice command's model call runs past its deadline (order-intake 3.2). A cap above the configured
    timeout never lengthens it."""
    wire = Wire('{"tool": "yes"}')
    rt = runtime(settings, wire)
    rt.ask(ASK, "s", "u", timeout=2.5)
    rt.ask(ASK, "s", "u", timeout=50)
    rt.ask(ASK, "s", "u")
    assert [r.extensions["timeout"]["read"] for r in wire.requests] == [2.5, 5, 5]


def test_given_the_native_mode_then_the_provider_is_asked_to_hold_the_answer_to_the_schema():
    """Risk: the measured alternative sends something else than a JSON schema of the answer type."""
    wire = Wire('{"tool": "yes"}')
    runtime(LOCAL, wire, mode="native").ask(ASK, "s", "u")
    fmt = wire.body["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["schema"]["properties"]["tool"]["enum"] == ["yes", "no"]
    assert wire.body["messages"][0] == {"role": "system", "content": "s"}  # no schema text added to the prompt


# --- the agent's limits (ADR-0019 rules 5 and 8) --------------------------------------------------------------------


def test_given_an_intent_then_the_model_is_offered_no_tools_and_only_the_intents_words():
    """Risk: the runtime gives the model a tool, or adds its own words to the prompt (rule 5)."""
    model, seen = scripted('{"tool": "yes"}')
    ModelRuntime(LOCAL, model).ask(ASK, "sys", "usr")
    (info,) = seen
    assert info.function_tools == [] and info.output_tools == [] and info.allow_text_output
    assert info.instructions == "sys"


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("not json", "not json"),
        ('Sure: {"tool": "yes"}', "not json"),
        ('{"tool": "maybe"}', "unknown tool"),
        ('{"n": 1}', "unknown tool"),
        ("[1, 2]", "unknown tool"),
    ],
)
def test_given_an_answer_of_another_shape_then_it_is_invalid_and_the_model_is_not_asked_again(text, reason):
    """Risk: the runtime asks the model again (a second, different answer), or a bad answer is taken (rule 8)."""
    model, seen = scripted(text, '{"tool": "yes"}')
    with pytest.raises(ModelInvalid, match=f"^{reason}$"):
        ModelRuntime(LOCAL, model).ask(ASK, "s", "u")
    assert len(seen) == 1


@pytest.mark.parametrize("settings", [LOCAL, HOSTED], ids=["local", "hosted"])
@pytest.mark.parametrize("failure", [503, httpx2.ReadTimeout, httpx2.ConnectError])
def test_given_a_failed_request_then_it_is_sent_once_and_the_retry_is_the_callers(settings, failure):
    """Risk: the provider's SDK retries on its own, so one try takes several requests and the deadline (rule 8)."""
    wire = Wire(failure)
    with pytest.raises((ModelUnavailable, ModelTimeout)):
        runtime(settings, wire).ask(ASK, "s", "u")
    assert len(wire.requests) == 1


# --- failure mapping (zalo-intake 9.7-9.9, kept) --------------------------------------------------------------------

COMMON = [
    (httpx2.ConnectError, ModelUnavailable, "ConnectionError"),
    (httpx2.ConnectTimeout, ModelUnavailable, "ConnectTimeout"),
    (httpx2.ReadTimeout, ModelTimeout, "timeout"),
    (httpx2.ReadError, ModelUnavailable, "ConnectionError"),
    (httpx2.RemoteProtocolError, ModelUnavailable, "ConnectionError"),
    (httpx2.PoolTimeout, ModelUnavailable, "ConnectTimeout"),
    (httpx2.WriteTimeout, ModelUnavailable, "ConnectionError"),
    (httpx2.WriteError, ModelUnavailable, "ConnectionError"),
    (httpx2.DecodingError, ModelTimeout, "DecodingError"),
    (httpx2.TooManyRedirects, ModelTimeout, "TooManyRedirects"),
    (httpx2.UnsupportedProtocol, ModelTimeout, "UnsupportedProtocol"),
    (httpx2.ProxyError, ModelUnavailable, "ConnectionError"),  # a proxy that refuses CONNECT (407, 502)
    ("not json", ModelInvalid, "not json"),
    ('{"tool": "maybe"}', ModelInvalid, "unknown tool"),
    # no answer at all, as before: an empty or undecodable body, no content, a tool call, a null choice
    (body(b""), ModelInvalid, "not json"),
    (body(b"{oops"), ModelInvalid, "not json"),
    (answer(content=None), ModelInvalid, "not json"),
    (answer(content=""), ModelInvalid, "not json"),
    (answer(content="  "), ModelInvalid, "not json"),
    (answer(content="", reasoning="thinking only"), ModelInvalid, "not json"),
    (answer(content=None, tool_calls=TOOL_CALL), ModelInvalid, "not json"),
    (answer(content='{"tool": "yes"}', tool_calls=TOOL_CALL), ModelInvalid, "not json"),
    (httpx2.Response(200, json=_response(None)), ModelInvalid, "not json"),
]


@pytest.mark.parametrize(
    ("reply", "kind", "reason"),
    [
        *COMMON,
        (404, ModelUnavailable, "model missing"),
        (500, ModelTimeout, "ollama 500"),
        (503, ModelTimeout, "ollama 503"),
        (400, ModelInvalid, "ollama 400"),
        (401, ModelInvalid, "ollama 401"),
        (408, ModelInvalid, "ollama 408"),
    ],
)
def test_given_a_local_failure_then_it_maps_to_the_same_kind_and_reason_as_before(reply, kind, reason):
    with pytest.raises(kind, match=f"^{reason}$"):
        runtime(LOCAL, Wire(reply)).ask(ASK, "s", "u")


@pytest.mark.parametrize(
    ("reply", "kind", "reason"),
    [
        *COMMON,
        (401, ModelUnavailable, "cloudflare 401"),
        (403, ModelUnavailable, "cloudflare 403"),
        (404, ModelUnavailable, "cloudflare 404"),
        (429, ModelUnavailable, "cloudflare 429"),
        (502, ModelUnavailable, "cloudflare 502"),
        (503, ModelUnavailable, "cloudflare 503"),
        (504, ModelUnavailable, "cloudflare 504"),
        (408, ModelTimeout, "cloudflare 408"),
        (500, ModelTimeout, "cloudflare 500"),
        (501, ModelTimeout, "cloudflare 501"),
        (400, ModelInvalid, "cloudflare 400"),
        (422, ModelInvalid, "cloudflare 422"),
    ],
)
def test_given_a_hosted_failure_then_it_maps_to_the_same_kind_and_reason_as_before(reply, kind, reason):
    with pytest.raises(kind, match=f"^{reason}$"):
        runtime(HOSTED, Wire(reply)).ask(ASK, "s", "u")


def test_given_a_response_with_no_answer_then_it_is_invalid():
    """Risk: an empty or malformed response from the provider is retried for ever as if it were a timeout."""
    wire = Wire(httpx2.Response(200, json={"id": "x", "object": "chat.completion", "created": 1, "model": "m"}))
    with pytest.raises(ModelInvalid, match="^not json$"):
        runtime(LOCAL, wire).ask(ASK, "s", "u")


@pytest.mark.parametrize("settings", [LOCAL, HOSTED], ids=["local", "hosted"])
def test_given_a_tool_call_reply_then_the_tool_call_limit_stops_it_after_one_request(settings, monkeypatch):
    """Risk: the model calls a tool it was never offered and the runtime goes on (looks it up, asks again) instead of
    stopping at the limit of no tool calls (rule 5 and 8)."""
    seen: list[type] = []
    real = runtime_module.to_model_error
    monkeypatch.setattr(runtime_module, "to_model_error", lambda e, p: (seen.append(type(e)), real(e, p))[1])
    wire = Wire(answer(content=None, tool_calls=TOOL_CALL))
    with pytest.raises(ModelInvalid, match="^not json$"):
        runtime(settings, wire).ask(ASK, "s", "u")
    assert len(wire.requests) == 1 and seen == [UsageLimitExceeded]


def test_given_any_call_then_it_runs_with_one_request_no_tool_calls_and_no_retry(monkeypatch):
    """Risk: a limit of rule 8 is dropped from the call, and only the model's good behaviour keeps it to one request."""
    calls: list[dict] = []
    real = Agent.run_sync

    def spy(self, *args, **kwargs):
        calls.append(kwargs)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Agent, "run_sync", spy)
    model, _ = scripted('{"tool": "yes"}')
    ModelRuntime(LOCAL, model).ask(ASK, "s", "u", timeout=3)
    (kwargs,) = calls
    limits = kwargs["usage_limits"]
    assert (limits.request_limit, limits.tool_calls_limit) == (1, 0)
    assert kwargs["model_settings"] == {"temperature": 0, "timeout": 3, "max_retries": 0}


@pytest.mark.parametrize(
    ("error", "kind", "reason"),
    [
        (ModelRequestTimeout("m", 3.0, setting="request_timeout"), ModelTimeout, "timeout"),
        (ModelAPIError("m", "the SDK failed"), ModelTimeout, "ModelAPIError"),
        (UsageLimitExceeded("limit"), ModelInvalid, "not json"),
        (AgentRunError("other"), ModelInvalid, "AgentRunError"),
    ],
)
def test_given_a_runtime_error_with_no_http_reply_then_it_maps_as_documented(error, kind, reason):
    """Risk: a runtime error the fake transport cannot produce maps to another kind (error_map.py table)."""
    failure = to_model_error(error, "ollama")
    assert isinstance(failure, kind) and str(failure) == reason


def test_given_a_response_the_runtime_cannot_read_then_it_is_invalid_and_logged_with_its_class_only(caplog):
    """Risk: a bug in the runtime or here looks like a model's bad answer, a silent permanent "not json"; or the log
    line carries the answer."""
    wire = Wire(httpx2.Response(200, json=_response(None)))
    with caplog.at_level(logging.ERROR), pytest.raises(ModelInvalid, match="^not json$"):
        runtime(LOCAL, wire).ask(ASK, "s", "u")
    (record,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.getMessage() == "model_response_unreadable intent=test error=AttributeError"
    assert record.exc_info is None


def test_given_a_bad_ollama_address_then_no_runtime_is_built_and_the_setting_is_named():
    """Risk: an `OLLAMA_URL` with a bad port raises the HTTP client's own error, which nothing above knows (before
    this step: every message failed one try at a time)."""
    with pytest.raises(ValueError, match="^OLLAMA_URL is not a valid address$"):
        create_model_runtime(ModelSettings("ollama", "qwen", 5, "http://o:abc"))


# --- privacy (9.10, Q-SEC-4, NFR-1) ---------------------------------------------------------------------------------


@pytest.mark.parametrize("reply", [401, 500, 400, httpx2.ConnectError, httpx2.ReadTimeout, httpx2.ReadError])
def test_given_a_hosted_failure_whose_cause_holds_the_token_then_the_raised_error_does_not(reply):  # 9.10
    with pytest.raises((ModelUnavailable, ModelTimeout, ModelInvalid)) as e:
        runtime(HOSTED, Wire(reply)).ask(ASK, "s", "u")
    assert TOKEN not in str(e.value) and TOKEN not in repr(e.value) and e.value.__cause__ is None


def test_given_a_hosted_runtime_then_its_repr_does_not_show_the_token():
    assert TOKEN not in repr(runtime(HOSTED, Wire("{}")))


def test_given_a_failing_hosted_call_logged_with_traceback_then_the_token_is_absent_from_the_log_line():  # 9.10
    out = io.StringIO()
    handler = setup_logging([TOKEN], stream=out)
    try:
        try:
            runtime(HOSTED, Wire(httpx2.ConnectError)).ask(ASK, "s", "u")
        except ModelUnavailable:
            logging.getLogger("x").exception("hosted call failed")
    finally:
        logging.getLogger().removeHandler(handler)
    text = out.getvalue()
    assert "hosted call failed" in text and TOKEN not in text


def test_given_a_hosted_call_at_info_then_no_line_shows_the_url_or_the_account():
    """Risk: the runtime's HTTP client logs every request URL, which holds the Cloudflare account id (Q-SEC-4)."""
    out = io.StringIO()
    handler = setup_logging([TOKEN], stream=out)
    try:
        runtime(HOSTED, Wire('{"tool": "yes"}')).ask(ASK, "s", "u")
    finally:
        logging.getLogger().removeHandler(handler)
    assert logging.getLogger("httpx2").getEffectiveLevel() == logging.WARNING
    assert "acct" not in out.getvalue() and "cloudflare.com" not in out.getvalue()


def test_given_a_call_then_genai_spans_are_made_without_the_prompt_or_the_answer():
    """Risk: a span records message text or a customer's name and sends it wherever spans go (Q-SEC-4)."""
    exporter = InMemorySpanExporter()
    tracer = TracerProvider()
    tracer.add_span_processor(SimpleSpanProcessor(exporter))
    wire = Wire('{"tool": "yes", "n": "Lê Hương"}')
    runtime(LOCAL, wire, tracer_provider=tracer).ask(ASK, "SECRET-INSTRUCTIONS", "mai 2 phần, Lê Hương")
    spans = exporter.get_finished_spans()
    assert any(s.attributes.get("gen_ai.request.model") == "qwen" for s in spans)
    recorded = json.dumps(
        [[dict(s.attributes or {}), [dict(e.attributes or {}) for e in s.events]] for s in spans],
        ensure_ascii=False,
        default=str,
    )
    for private in ("SECRET-INSTRUCTIONS", "mai 2 phần", "Lê Hương"):
        assert private not in recorded


def test_given_a_call_then_no_connection_is_opened_but_the_providers(monkeypatch):
    """Risk: the runtime calls home (an update check, price lists, tokenizer files) from the shop's computer (NFR-1,
    story 4.6). The provider here is a fake transport, so any socket opened is something else."""
    opened: list = []

    def connect(sock, address):
        opened.append(address)
        raise OSError("no network in this test")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect)
    for settings in (LOCAL, HOSTED):
        assert runtime(settings, Wire('{"tool": "yes"}')).ask(ASK, "s", "u") == Reply(tool="yes")
    assert opened == []


def test_given_the_adapter_is_imported_then_pydantic_ais_update_check_and_banner_are_off():
    """Risk: the shop's computer calls the runtime's update server, which is not a model call it asked for (NFR-1)."""
    assert "PYDANTIC_AI_NO_VERSION_CHECK" in os.environ and "PYDANTIC_AI_NO_BANNER" in os.environ


# --- routing (9.1-9.4) ----------------------------------------------------------------------------------------------


def test_create_model_runtime_builds_the_model_of_the_configured_provider():
    local = create_model_runtime(ModelSettings("ollama", "q", 5, "http://o"))
    assert isinstance(local.model, OpenAIChatModel) and local.model.base_url == "http://o/v1/"
    hosted = create_model_runtime(HOSTED)
    assert isinstance(hosted.model, CloudflareChatModel) and hosted.mode == runtime_module.DEFAULT_MODE == "prompted"


@pytest.mark.parametrize(
    "settings,match",
    [
        (ModelSettings("openai", "m", 5), "LLM_PROVIDER"),
        (ModelSettings("cloudflare", "m", 5, cloudflare_api_token="t"), "CLOUDFLARE_ACCOUNT_ID"),
        (ModelSettings("cloudflare", "m", 5, cloudflare_account_id="a"), "CLOUDFLARE_API_TOKEN"),
    ],
)
def test_given_bad_settings_then_no_runtime_is_built_and_the_setting_is_named(settings, match):
    with pytest.raises(ValueError, match=match):
        create_model_runtime(settings)


def test_token_is_not_in_settings_repr():
    assert "tok-123" not in repr(ModelSettings("cloudflare", "m", 5, cloudflare_api_token="tok-123"))

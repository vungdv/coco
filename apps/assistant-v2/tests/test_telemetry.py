import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant.event import CloudEvent
from assistant.telemetry import telemetry
from assistant.turn import run_turn

TEXT = "nhớ để ít cơm nhé"
TRACE_ID = "0af7651916cd43dd8448eb211c80319c"
EVENT = CloudEvent.model_validate(
    {
        "specversion": "1.0",
        "id": "g8209/1765593000000_42",
        "source": "/channels/zalo/g8209",
        "type": "intake.zalo.message.v1",
        "time": "2026-12-21T09:30:00+07:00",
        "traceparent": f"00-{TRACE_ID}-b7ad6b7169203331-01",
        "data": {"text": TEXT, "sender": "Mai", "is_self": False},
    }
)

TRANSCRIPT = "Hương thêm 2"
SPOKEN = EVENT.model_copy(
    update={"type": "intake.voice.command.v1", "data": {"transcript": TRANSCRIPT, "delivery_date": "2026-12-21"}}
)


@pytest.fixture
def collector(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, bytes]]:
    """A stand-in for the OpenTelemetry Collector: what it received, by path."""
    received: dict[str, bytes] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received[self.path] = received.get(self.path, b"") + body
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{server.server_port}")
    yield received
    server.shutdown()
    server.server_close()


def run(args: dict[str, object]) -> None:
    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart("record_order", args)])

    with telemetry():
        run_turn(FunctionModel(answer), EVENT)


def test_a_run_sends_its_trace_and_token_metrics(collector: dict[str, bytes]) -> None:
    """Given a collector, when one event is handled, then the run's spans and tokens arrive before the command
    ends: protects against a short run that exits with its telemetry unsent."""
    run({"op": "note", "note": TEXT})

    for name in (b"assistant-v2", b"invoke_agent order_assistant", b"chat ", b"execute_tool record_order"):
        assert name in collector["/v1/traces"]
    assert b"gen_ai.client.token.usage" in collector["/v1/metrics"]


def test_a_run_joins_the_trace_of_its_event(collector: dict[str, bytes]) -> None:
    """Given an event with a `traceparent`, when it is handled, then the run's spans carry that trace id: protects
    against a trace that breaks between the Zalo reader and the agent."""
    run({"op": "note", "note": TEXT})

    assert bytes.fromhex(TRACE_ID) in collector["/v1/traces"]


def test_the_customers_words_are_never_sent(collector: dict[str, bytes]) -> None:
    """Given a message whose text the model repeats, when the run succeeds or its answer is refused, then the text is
    in nothing sent: protects customers' words (Q-SEC-4), also inside a recorded error."""
    run({"op": "note", "note": TEXT})
    with pytest.raises(UnexpectedModelBehavior):
        run({"op": TEXT})

    assert b"UnexpectedModelBehavior" in collector["/v1/traces"]
    assert TEXT.encode() not in b"".join(collector.values())


def test_the_chefs_words_are_never_sent(collector: dict[str, bytes]) -> None:
    """Given a spoken command whose words the model repeats, when the run succeeds or its answer is refused, then the
    words are in nothing sent: protects customers' names (Q-SEC-4), also inside a recorded error."""

    def speak(op: str) -> None:
        answer = json.dumps({"tool": "kitchen_command", "customer": TRANSCRIPT, "op": op}, ensure_ascii=False)
        with telemetry():
            run_turn(FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart(answer)])), SPOKEN)

    speak("add")
    with pytest.raises(UnexpectedModelBehavior):
        speak(TRANSCRIPT)

    assert b"UnexpectedModelBehavior" in collector["/v1/traces"]
    assert TRANSCRIPT.encode() not in b"".join(collector.values())

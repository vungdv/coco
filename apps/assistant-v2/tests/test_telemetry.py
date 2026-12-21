from collections.abc import Iterator
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant.telemetry import telemetry
from assistant.turn import run_turn

TEXT = "nhớ để ít cơm nhé"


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
        run_turn(FunctionModel(answer), TEXT, date(2026, 12, 21))


def test_a_run_sends_its_trace_and_token_metrics(collector: dict[str, bytes]) -> None:
    """Given a collector, when one message is handled, then the run's spans and tokens arrive before the command
    ends: protects against a short run that exits with its telemetry unsent."""
    run({"op": "note", "note": TEXT})

    for name in (b"assistant-v2", b"invoke_agent order_assistant", b"chat ", b"execute_tool record_order"):
        assert name in collector["/v1/traces"]
    assert b"gen_ai.client.token.usage" in collector["/v1/metrics"]


def test_the_customers_words_are_never_sent(collector: dict[str, bytes]) -> None:
    """Given a message whose text the model repeats, when the run succeeds or its answer is refused, then the text is
    in nothing sent: protects customers' words (Q-SEC-4), also inside a recorded error."""
    run({"op": "note", "note": TEXT})
    with pytest.raises(UnexpectedModelBehavior):
        run({"op": TEXT})

    assert b"UnexpectedModelBehavior" in collector["/v1/traces"]
    assert TEXT.encode() not in b"".join(collector.values())

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx2
import pytest
from pydantic_ai._version_check import version_check_enabled
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant import cli
from assistant.adapters.event_queue import EventQueueClient
from assistant.adapters.order_book import OrderBookClient
from assistant.preorder import ZALO_MESSAGE_V1
from assistant.voice import COMMAND_V1
from tests.fake_event_queue import API_KEY, SUPABASE_URL, FakeEventQueueApi, events_of
from tests.preorder_answer import preorder_answer

SAMPLE = Path(__file__).resolve().parent / "data" / "input.jsonl"
COMMAND = TextPart('{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}')
ORDER = {"id": "o1", "customer_id": "zalo:42", "delivery_date": "2026-12-22", "quantity": 2}


class Answers:
    """A system that answers its check."""

    def check(self) -> None:
        pass


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_the_command_runs_the_worker_on_the_queue_model_and_order_book_it_makes(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """Given a spoken command and a Zalo order waiting in the queue, when the command runs, then the model, queue and
    order book it makes from its settings handle both, the pre-order turn reads the customer's open orders, both lines
    reach the Order API, the chef's answer waits in the chef's own queue and the inboxes are left empty; and when `kill`
    comes while the order is being saved, the command acks it and exits with 143 instead of waiting: protects against
    wiring that leaves out a part, so that each part passes its own tests and the command does nothing, and against a
    stop that drops the event in hand. The log holds each event's key and no name, and the library's update check is
    off (order-intake 2.1, 4.6)."""
    api = FakeEventQueueApi()
    sample = events_of(SAMPLE)
    spoken = next(e for e in sample if e["type"] == COMMAND_V1)
    in_time = spoken | {"data": spoken["data"] | {"deadline": time.time() + 105}}
    api.publish("inbox.voice", in_time)
    message = next(e for e in sample if e["type"] == ZALO_MESSAGE_V1)
    api.publish("inbox.zalo", message)
    called: list[httpx2.Request] = []

    def order_api(request: httpx2.Request) -> httpx2.Response:
        called.append(request)
        if request.method == "GET":
            return httpx2.Response(200, json={"orders": []})
        line = json.loads(request.content)
        if line["source"] == "zalo":
            os.kill(os.getpid(), signal.SIGTERM)  # `kill` while the Zalo line is being saved
        stored = {"op": line["op"], "quantity": 1}
        order = ORDER | {"delivery_date": line["delivery_date"], "quantity": line["quantity"], "line": stored}
        return httpx2.Response(201, json=order)

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        zalo = "Zalo group" in (info.instructions or "")
        return ModelResponse(parts=[preorder_answer("record_order", op="add", qty=2, date=None) if zalo else COMMAND])

    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    monkeypatch.setenv("HEALTH_PORT", "0")  # any free one
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_API_KEY", API_KEY)
    monkeypatch.setenv("PYDANTIC_AI_NO_VERSION_CHECK", "")  # so that it is put back after the test
    monkeypatch.delenv("PYDANTIC_AI_NO_VERSION_CHECK")
    monkeypatch.delenv("DO_NOT_TRACK", raising=False)
    assert version_check_enabled()
    monkeypatch.setattr(cli, "model_check_from_env", lambda: Answers())
    monkeypatch.setattr(cli, "ollama_model", lambda *args: FunctionModel(answer))
    monkeypatch.setattr(cli, "queue_from_env", lambda meter: EventQueueClient(SUPABASE_URL, API_KEY, http=api.client()))
    order_book = OrderBookClient(SUPABASE_URL, API_KEY, http=httpx2.Client(transport=httpx2.MockTransport(order_api)))
    monkeypatch.setattr(cli, "order_book_from_env", lambda meter: order_book)

    with pytest.raises(SystemExit) as exit:
        cli.main()

    assert exit.value.code == 128 + signal.SIGTERM

    assert not version_check_enabled()
    out = capfd.readouterr().out
    assert "Mai" not in out
    voice_line, zalo_line = [line for line in map(json.loads, out.splitlines()) if line["event"] == "event_handled"]
    assert (voice_line["key"], voice_line["intent"], voice_line["status"]) == (spoken["id"], "voice", "done")
    assert voice_line["line"] == {"result": "stored", "op": "set", "date": "2026-12-21", "total": 4}
    assert voice_line["answered"] is True
    assert (zalo_line["key"], zalo_line["intent"], zalo_line["status"]) == (message["id"], "preorder", "done")
    assert zalo_line["line"] == {"result": "stored", "op": "add", "date": "2026-12-22", "total": 2}
    assert [r.method for r in called] == ["GET", "POST", "GET", "POST"]  # the first is the check at the start
    assert api.queues["inbox.voice"] == api.queues["inbox.zalo"] == []
    [answer_row] = api.queues[spoken["replyto"]]
    assert answer_row["event"]["subject"] == spoken["id"]
    assert answer_row["event"]["data"]["result"] == {
        "op": "set",
        "order_id": "o1",
        "customer_name": "Mai",
        "quantity": 4,
        "delta": 1,
    }


# --- error conditions -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("unset", ["SUPABASE_URL", "SUPABASE_API_KEY"])
def test_a_missing_supabase_setting_stops_the_command_and_names_it(monkeypatch: pytest.MonkeyPatch, unset: str) -> None:
    """Given one of the two Supabase settings unset, when the queue is made, then the command stops and names it:
    protects against a run that fails later with an unclear error."""
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_API_KEY", API_KEY)
    monkeypatch.delenv(unset)

    with pytest.raises(SystemExit, match=f"^set {unset}$"):
        cli.queue_from_env()


def test_a_crash_in_native_code_prints_where_it_happened() -> None:
    """Given the command running, when native code crashes (here a read of address 0, as a broken C or Rust extension
    would), then the process dies with SIGSEGV and stderr holds the Python traceback down to the command: protects
    against a crash that leaves only "Segmentation fault" and nothing to find its cause with."""
    crash = (
        "import ctypes\nfrom assistant import cli\ncli.queue_from_env = lambda meter: ctypes.string_at(0)\ncli.main()\n"
    )

    done = subprocess.run(
        [sys.executable, "-c", crash],
        capture_output=True,
        text=True,
        timeout=30,
        env=os.environ | {"OTEL_SDK_DISABLED": "true", "SUPABASE_URL": SUPABASE_URL, "SUPABASE_API_KEY": API_KEY},
    )

    assert done.returncode == -signal.SIGSEGV
    assert "Fatal Python error: Segmentation fault" in done.stderr
    assert 'cli.py", line' in done.stderr and "in main" in done.stderr

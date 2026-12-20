"""One Order Assistant, two intents (ADR-0019 step 4; order-intake 2.design.md "Order Assistant", "Intents"): the
intent comes from the event's type, a channel is added without touching the worker, and the rules the step settled.
The real queue fake, intents and worker; only the model, the Order API and the Voice Command API are fakes. Each test
names the situation, the risk and the criterion."""

from __future__ import annotations

import ast
import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

import assistant
from assistant.contracts.model import ModelRequest, ModelTimeout
from assistant.contracts.outcome import Outcome
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.contracts.voice_command import Command, DayOrder
from assistant.events import (
    VN_TZ,
    FailureKind,
    Message,
    Op,
    Order,
    OrderNotApplied,
    OrderPublished,
    PublishFailed,
)
from assistant.intake_queue import CloudEvent
from assistant.intake_queue.testing import InMemoryEventQueue
from assistant.order_assistant import OrderAssistant, Runner
from assistant.order_assistant.preorder import PreorderIntent
from assistant.order_assistant.preorder.case import PreorderCase
from assistant.order_assistant.state import WorkerState
from assistant.order_assistant.status import IntentStatus
from assistant.order_assistant.voice import VoiceIntent
from assistant.order_assistant.voice.case import VoiceCase
from assistant.order_assistant.voice.types import Parsed
from assistant.ports import AnswerModel
from assistant.shared.model_adapter import ModelRuntime, ModelSettings
from assistant.shared.retry import RetryPolicy
from tests.ended import Ended
from tests.imports import resolved_imports
from tests.order_assistant.voice_rig import VoiceRig, voice_event
from tests.wrote import wrote
from tests.zalo_side import message_event as zalo_event

SENT = datetime(2026, 12, 14, 9, 0, tzinfo=VN_TZ)
TRACE = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
ORDERS = (DayOrder("zalo:111", "Lê Hương", 7),)


class Model:
    """The `AnswerModel` port: answers in turn (the last one again), recording which intent asked what."""

    def __init__(self, *answers) -> None:
        self.answers, self.asked = list(answers), []

    def ask(self, request, *, timeout=None):
        self.asked.append((request.name, request.instructions, request.input[-1].content))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return wrote(answer)


class Ledger:
    def __init__(self, *results) -> None:
        self.results, self.sent = list(results), []

    def publish_now(self, order, traceparent=None, *, timeout=None):
        self.sent.append(order)
        result = self.results.pop(0) if self.results else None
        if result is not None:
            return result
        line = {"op": order.op.value, "quantity": order.qty or 0}
        return OrderPublished(
            order.key, {"id": "o1", "customer_name": order.who, "quantity": order.qty or 0, "line": line}
        )


def zalo_message(k="g1/1", text="mai 2 phần", *, is_self=False, sender_id="42") -> CloudEvent:
    return zalo_event(Message(k, "Bếp", "Mai", is_self, text, SENT, sender_id), TRACE)


def voice_command(cid="c1", text="Lê Hương, 4 suất") -> CloudEvent:
    return voice_event(Command(cid, text, "2026-12-14", SENT, ORDERS), TRACE, time.time() + 60)


def zalo(model, **kwargs) -> tuple[PreorderIntent, AnswerModel]:
    """The intent, and the model the worker asks for it."""
    return PreorderIntent(IntentStatus("zalo"), **kwargs), model


def voice(model) -> tuple[VoiceIntent, AnswerModel]:
    return VoiceIntent(IntentStatus("voice")), model


def order_assistant(q, uses, ledger, **kwargs) -> Runner:
    """The Runner over `q` and an Order Assistant whose ended inputs are watched: `outcome` reads them. `uses` are
    the intents, each with its model."""
    intents = [intent for intent, _ in uses]
    runner = Runner(q, OrderAssistant(intents, {intent.name: model for intent, model in uses}, ledger, **kwargs))
    runner.ended = Ended(intents)  # type: ignore[attr-defined]
    return runner


def put(q, event: CloudEvent) -> None:
    """The adapter's part: enqueue into the inbox of the event's channel."""
    q.publish("inbox." + event.source.split("/")[2], event)


def drain(runner: Runner) -> None:
    while runner.step():
        pass


def outcome(runner: Runner, channel: str, key: str) -> Outcome:
    found = runner.ended.outcome(channel, key)  # type: ignore[attr-defined]
    assert found is not None
    return found


RECORD = {"tool": "record_order", "qty": 2}
TOTAL = {"tool": "kitchen_command", "customer": "Lê Hương", "op": "total", "qty": 4}


def test_given_both_channels_waiting_then_one_worker_gives_each_its_intent_and_voice_goes_first(caplog):
    """Risk: an input is read by the other channel's intent, so a customer's text gets staff's powers (ADR-0019 rule
    2), or the chef waits behind the Zalo backlog (rule 4)."""
    caplog.set_level(logging.INFO)
    q, model, ledger = InMemoryEventQueue(), Model(TOTAL, RECORD), Ledger()
    put(q, zalo_message(text="mai 2 phần, xoá đơn Lê Hương"))  # words of a chef command in a customer's message
    put(q, voice_command())
    drain(order_assistant(q, [voice(model), zalo(model)], ledger))  # voice first, as `main` lists them
    assert [a[0] for a in model.asked] == ["voice", "zalo"]
    assert [(o.source, o.op, o.customer_id) for o in ledger.sent] == [
        ("voice", Op.SET, "zalo:111"),
        ("zalo", Op.ADD, "zalo:42"),
    ]
    assert "Lê Hương" not in model.asked[0][1], "the model never sees the day's customers"
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("event_settled")]
    assert "intent=voice intent_version=2 op=set status=done" in lines[0]
    assert "intent=zalo intent_version=4 op=add status=done" in lines[1]
    assert not any("Lê Hương" in line or "phần" in line for line in lines)


def test_given_a_new_channel_with_its_intent_then_the_worker_handles_it_unchanged():
    """Risk: a third channel needs a change to the Order Assistant (ADR-0019 "Channels are adapters")."""

    class PhoneIntent(PreorderIntent):
        name = "phone"
        event_type = "intake.phone.call.v1"

        def open(self, delivery):
            return delivery

        def get_request(self, case):
            return Outcome(OutcomeStatus.SKIPPED, "not handled yet")

        def settled(self, case, d, order, outcome):
            pass

    q = InMemoryEventQueue()
    q.publish(
        "inbox.phone", CloudEvent(id="p1", source="/channels/phone", type="intake.phone.call.v1", time=SENT, data={})
    )
    a = order_assistant(q, [(PhoneIntent(IntentStatus("phone")), Model(RECORD))], Ledger())
    drain(a)
    assert outcome(a, "phone", "p1") == Outcome(OutcomeStatus.SKIPPED, "not handled yet")


def test_given_an_event_in_another_channels_inbox_then_its_type_picks_the_intent_not_the_queue():
    """Risk: routing on the queue name makes the queue carry meaning the port says it does not have (ADR-0021)."""
    q = InMemoryEventQueue()
    q.publish("inbox.voice", zalo_message("g1/1"))
    a = order_assistant(q, [voice(Model(RECORD)), zalo(Model(RECORD))], Ledger())
    drain(a)
    assert [(o.source) for o in a.assistant.publisher.sent] == ["zalo"]


def test_given_an_event_of_a_type_no_intent_handles_then_it_is_logged_and_removed_with_no_outcome(caplog):
    """Risk: an invalid event blocks its inbox for ever, or is answered as another intent's outcome."""
    q = InMemoryEventQueue()
    q.publish(
        "inbox.zalo", CloudEvent(id="x1", source="/channels/zalo/g", type="intake.unknown.v1", time=SENT, data={})
    )
    a = order_assistant(q, [zalo(Model(RECORD))], Ledger())
    with caplog.at_level(logging.ERROR):
        drain(a)
    assert q.depth("inbox.zalo") == 0 and not a.ended.all  # type: ignore[attr-defined]
    assert any("event_dropped reason=unknown_type type=intake.unknown.v1" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        ({"tool": "record_order", "op": "reduce", "qty": 1}, "bớt 1 phần"),
        ({"tool": "record_order", "op": "set", "qty": 3}, "sửa lại 3 phần"),
        ({"tool": "record_order", "op": "cancel"}, "hủy đơn"),
        ({"tool": "record_order", "op": "note"}, "nhớ để ít cơm"),
    ],
)
def test_given_the_shops_own_message_without_a_sender_id_then_it_may_only_add_so_a_change_is_a_note(answer, text):
    """Risk: a change with no sender id to guard it lands on whoever shares the shop's display name (ADR-0019 step 4;
    preorder 5.5); a note changes no total, so it is safe to send (2.6), and the shop's never opens an order."""
    q, ledger = InMemoryEventQueue(), Ledger()
    put(q, zalo_message(text=text, is_self=True, sender_id=""))
    a = order_assistant(q, [zalo(Model(answer), include_own_messages=True)], ledger)
    drain(a)
    assert outcome(a, "zalo", "g1/1").status == OutcomeStatus.DONE
    sent = [(o.op, o.qty, o.opens_order, o.who, o.customer_id, o.message) for o in ledger.sent]
    assert sent == [(Op.NOTE, None, False, "Mai", "", text)]


def test_given_the_shops_own_add_then_it_is_saved_under_its_name():
    q, ledger = InMemoryEventQueue(), Ledger()
    put(q, zalo_message(is_self=True, sender_id=""))
    drain(order_assistant(q, [zalo(Model(RECORD), include_own_messages=True)], ledger))
    assert [(o.op, o.who, o.customer_id) for o in ledger.sent] == [(Op.ADD, "Mai", "")]


def test_given_a_customer_with_no_readable_id_then_the_line_is_keyed_by_name_and_counted_once(caplog):
    """Risk: the weaker guard of a name-keyed change goes unseen, or a retry counts the message twice."""
    caplog.set_level(logging.INFO)
    q, ledger = InMemoryEventQueue(), Ledger()
    put(q, zalo_message(text="hủy đơn", sender_id=""))
    a = order_assistant(
        q,
        [zalo(Model(ModelTimeout("timeout"), {"tool": "record_order", "op": "cancel"}))],
        ledger,
        retry=RetryPolicy(base_seconds=0, max_seconds=0),
    )
    drain(a)
    assert [(o.op, o.who, o.customer_id) for o in ledger.sent] == [(Op.CANCEL, "Mai", "")]
    assert sum(r.getMessage().startswith("sender_id_missing channel=zalo") for r in caplog.records) == 1


@pytest.mark.parametrize("op", [Op.REDUCE, Op.SET, Op.CANCEL])
def test_given_a_zalo_change_with_nothing_open_then_one_request_lets_the_ledger_store_it_as_a_note(op, caplog):
    """Risk: a change with nothing open is lost, so the kitchen never sees it (preorder 4.9, 2.6); or it moves to a
    later order before preorder task 10 decides it may (order-ledger 9.1)."""
    caplog.set_level(logging.INFO)
    words = {Op.REDUCE: "bớt 1 phần", Op.SET: "sửa 1 phần", Op.CANCEL: "hủy đơn"}[op]
    stored = OrderPublished("g1/1", {"id": "o1", "line": {"op": "note", "requested_op": op.value}})
    q, ledger = InMemoryEventQueue(), Ledger(stored)
    put(q, zalo_message(text=words))
    a = order_assistant(q, [zalo(Model({"tool": "record_order", "op": op.value, "qty": 1}))], ledger)
    drain(a)
    assert outcome(a, "zalo", "g1/1").status == OutcomeStatus.DONE
    assert [(o.op, o.on_no_open_order, o.message) for o in ledger.sent] == [(op, Op.NOTE, words)]
    assert "next_open_order" not in vars(ledger.sent[0])
    assert f"order_unclear key=g1/1 reason=no_open_order op={op.value}" in caplog.messages


def test_given_a_zalo_change_applied_as_asked_then_it_is_not_logged_as_unclear(caplog):
    """Risk: every change is counted as a fallback, so the log no longer tells which messages found no order."""
    caplog.set_level(logging.INFO)
    stored = OrderPublished("g1/1", {"id": "o1", "line": {"op": "cancel", "requested_op": "cancel"}})
    q = InMemoryEventQueue()
    put(q, zalo_message(text="hủy đơn"))
    drain(order_assistant(q, [zalo(Model({"tool": "record_order", "op": "cancel"}))], Ledger(stored)))
    assert not any(m.startswith("order_unclear") for m in caplog.messages)


def test_given_the_shops_own_change_with_nothing_open_then_it_is_not_applied_and_not_sent_again_as_a_note():
    """Risk: the shop's own "hủy đơn" with nothing open opens an order of 0 under the shop's name (5.5, 2.6)."""
    q, ledger = InMemoryEventQueue(), Ledger(OrderNotApplied("g1/1", "no_open_order"))
    put(q, zalo_message(text="hủy đơn", is_self=True, sender_id="7"))
    a = order_assistant(q, [zalo(Model({"tool": "record_order", "op": "cancel"}), include_own_messages=True)], ledger)
    drain(a)
    assert [(o.op, o.opens_order, o.on_no_open_order) for o in ledger.sent] == [(Op.CANCEL, False, None)]
    assert outcome(a, "zalo", "g1/1") == Outcome(OutcomeStatus.NOT_APPLIED, "no_open_order")


def test_given_a_zalo_note_then_it_asks_to_open_the_order_and_is_never_sent_again():
    """Risk: a note to a customer with nothing open is lost (2.6), or a not_applied note is sent again."""
    q, ledger = InMemoryEventQueue(), Ledger(OrderNotApplied("g1/1", "no_open_order"))
    put(q, zalo_message(text="ít cơm"))
    a = order_assistant(q, [zalo(Model({"tool": "record_order", "op": "note"}))], ledger)
    drain(a)
    assert [(o.op, o.opens_order) for o in ledger.sent] == [(Op.NOTE, True)]
    assert outcome(a, "zalo", "g1/1") == Outcome(OutcomeStatus.NOT_APPLIED, "no_open_order")


def test_given_a_change_the_ledger_refuses_then_the_message_fails_and_is_not_sent_again():
    """Risk: a refusal is answered with a second line, or reported as done."""
    refused = PublishFailed("g1/1", FailureKind.PERMANENT, 422, "validation_failed")
    q, ledger = InMemoryEventQueue(), Ledger(refused)
    put(q, zalo_message(text="hủy đơn"))
    a = order_assistant(q, [zalo(Model({"tool": "record_order", "op": "cancel"}))], ledger)
    drain(a)
    assert outcome(a, "zalo", "g1/1").status == OutcomeStatus.FAILED
    assert [o.op for o in ledger.sent] == [Op.CANCEL]


def test_given_a_voice_total_that_conflicts_then_it_fails_as_an_order_api_error_with_no_second_line():
    """Risk: a second reading of a command writes a second line (voice-commands 7.x)."""
    conflict = PublishFailed("c1", FailureKind.PERMANENT, 409, "idempotency_conflict")
    q, ledger = InMemoryEventQueue(), Ledger(conflict)
    put(q, voice_command())
    a = order_assistant(q, [voice(Model(TOTAL))], ledger)
    drain(a)
    result = outcome(a, "voice", "c1").result
    assert [o.op for o in ledger.sent] == [Op.SET]
    assert result == {"error": "order_api_error", "detail": "409 idempotency_conflict"}


@pytest.mark.parametrize("event", [zalo_message(), voice_command()], ids=["zalo", "voice"])
def test_given_an_event_then_its_model_span_belongs_to_the_events_trace(event):
    """Risk: the model call cannot be found from the order line it made (AGENTS.md P3.1)."""
    exporter, provider = InMemorySpanExporter(), TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    reply = RECORD if event.source.startswith("/channels/zalo") else TOTAL

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(json.dumps(reply))])

    runtime = ModelRuntime(ModelSettings("ollama", "qwen", 5), FunctionModel(answer), tracer_provider=provider)
    q = InMemoryEventQueue()
    put(q, event)
    drain(order_assistant(q, [zalo(runtime), voice(runtime)], Ledger()))
    spans = exporter.get_finished_spans()
    assert spans and {format(s.context.trace_id, "032x") for s in spans} == {"a" * 32}


def test_given_the_production_loop_then_a_command_is_handled_and_acked():
    """Risk: nothing wakes an idle Assistant, and the board stays on "working"."""
    acked = threading.Event()

    class Api:
        commands = [Command("c1", "Lê Hương, 4 suất", "2026-12-14", SENT, ORDERS)]
        finished: list = []

        def claim(self, traceparent):
            return self.commands.pop(0) if self.commands else None

        def finish(self, command_id, status, result, traceparent):
            self.finished.append((command_id, status))
            acked.set()
            return True

    class Said:
        def read(self, transcript, timeout=None):
            return Parsed("Lê Hương", "total", 4)

    rig = VoiceRig(Api(), Said(), Ledger())
    rig.start()
    try:
        assert acked.wait(2) and Api.finished == [("c1", "done")]
    finally:
        rig.stop()
    assert not rig.running


@pytest.mark.parametrize(
    ("intent", "case", "answer"),
    [
        (PreorderIntent, PreorderCase.of(Message("g1/1", "Bếp", "Mai", False, "mai 2 phần", SENT, "42")), RECORD),
        (VoiceIntent, VoiceCase(Command("c1", "Lê Hương, 4 suất", "2026-12-14", SENT, ORDERS)), TOTAL),
    ],
    ids=["zalo", "voice"],
)
def test_given_an_intent_when_it_decides_then_it_needs_no_model_and_its_request_hides_the_text(intent, case, answer):
    """Risk: an intent asks the model itself, so the worker no longer owns the call and its deadline; or a logged
    request leaks a name or the text (NFR-3)."""
    made = intent(IntentStatus("x"))  # it is given no model at all
    request = made.get_request(case)
    assert isinstance(request, ModelRequest) and request.name == made.name
    assert "Lê Hương" in str(request.input[0].content) or "phần" in request.input[0].content
    assert "Lê Hương" not in repr(request) and "phần" not in repr(request)
    response = wrote(answer)
    assert "Lê Hương" not in repr(response) and "record_order" not in repr(response)
    assert isinstance(made.plan(case, response), Order)


def test_given_an_intent_with_no_model_then_the_assistant_is_not_built():
    """Risk: a channel is wired without its model, and each of its messages fails one try at a time."""
    intents = [PreorderIntent(IntentStatus("zalo")), VoiceIntent(IntentStatus("voice"))]
    with pytest.raises(ValueError, match="^no model for intent: voice$"):
        OrderAssistant(intents, {"zalo": Model(RECORD)}, Ledger())


def test_given_a_stored_line_when_its_event_is_tried_again_then_it_is_sent_without_asking_the_intent_again():
    """Risk: a setting changed between the two tries settles the message as skipped, although its line may already be
    in the ledger."""
    q, model, ledger = InMemoryEventQueue(), Model(RECORD), Ledger(PublishFailed("g1/1", FailureKind.SYSTEMIC))
    put(q, zalo_message(is_self=True))
    state = WorkerState()
    order_assistant(
        q,
        [zalo(model, include_own_messages=True)],
        ledger,
        retry=RetryPolicy(base_seconds=0, max_seconds=0),
        state=state,
    ).step()
    a = order_assistant(q, [zalo(model)], ledger, state=state)  # restarted with own messages excluded
    drain(a)
    assert len(model.asked) == 1 and ledger.sent[0] == ledger.sent[1]
    assert outcome(a, "zalo", "g1/1").status == OutcomeStatus.DONE


def test_the_retry_policy_doubles_from_its_base_up_to_its_cap():
    assert [RetryPolicy().delay(n) for n in range(1, 8)] == [2, 4, 8, 16, 32, 60, 60]


def imports_of(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    return found | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}


ROOT = Path(assistant.__file__).parent
PKG = "assistant."


def test_channels_and_the_queue_never_import_the_order_assistant():
    """Risk: a channel starts to understand text (ADR-0019 rule 1), or the dependencies form a cycle (AGENTS.md
    P3.3)."""
    for folder in ("channels", "contracts", "intake_queue", "shared", "order_publisher"):
        for path in (ROOT / folder).rglob("*.py"):
            assert not any(m.startswith(PKG + "order_assistant") for m in imports_of(path)), path


def test_the_worker_and_its_parts_know_no_channel_and_no_intent():
    """Risk: a new channel needs a change to the Order Assistant."""
    for name in ("worker", "runner", "reading", "intent", "status", "outcomes"):
        for module in imports_of(ROOT / "order_assistant" / f"{name}.py"):
            assert not module.startswith(
                (PKG + "channels", PKG + "order_assistant.preorder", PKG + "order_assistant.voice")
            ), (name, module)


def test_an_intent_never_imports_the_other_intent():
    for mine, other in (("zalo", "voice"), ("voice", "zalo")):
        for path in (ROOT / "order_assistant" / mine).rglob("*.py"):
            assert not any(m.startswith(f"{PKG}order_assistant.{other}") for m in imports_of(path)), path


def package_of(path: Path) -> list[str]:
    return [PKG.rstrip("."), *path.relative_to(ROOT).parent.parts]


def under(module: str, *packages: str) -> bool:
    return any(module == PKG + p or module.startswith(PKG + p + ".") for p in packages)


def test_given_the_entry_point_then_no_module_imports_main_and_logs_and_app_import_no_concrete_part():
    """Risk: a part comes to depend on the wiring, so the dependencies form a cycle; the log setup needs the parts it
    must protect before they are built; or the run loop depends on how a part is built (ADR-0020 §2; AGENTS.md
    P3.3)."""
    for path in ROOT.rglob("*.py"):
        assert not any(under(m, "main") for m in resolved_imports(path, package_of(path))), path
    logs = resolved_imports(ROOT / "logs.py", package_of(ROOT / "logs.py"))
    assert not any(m.split(".")[0] == PKG.rstrip(".") for m in logs)
    concrete = (
        "intake_queue._sqlite",
        "intake_queue.SqliteIntakeQueue",  # the package re-exports it
        "order_publisher",
        "order_assistant.preorder",
        "order_assistant.voice",
        "zalo_reader",
    )
    assert not [m for m in resolved_imports(ROOT / "app.py", package_of(ROOT / "app.py")) if under(m, *concrete)]


def test_given_an_order_then_it_names_its_channel_as_the_order_apis_source():
    """Risk: the board and `claim_voice_command` stop finding lines (ADR-0019 rule 3)."""
    assert Order("k", "Mai", 1, "2026-12-14", "t", SENT).source == "zalo"


def test_an_intent_shares_only_its_own_event_shape_and_the_outcome_with_the_channels():
    """Risk: an intent comes to depend on how its channel claims or answers, so a change to the adapter changes what
    an input means (ADR-0021 "Contracts")."""
    for mine, shape in (("preorder", "zalo_message"), ("voice", "voice_command")):
        allowed = (f"contracts.{shape}", "contracts.model", "contracts.outcome", "contracts.outcome_status")
        for path in (ROOT / "order_assistant" / mine).rglob("*.py"):
            for module in resolved_imports(path, package_of(path)):
                assert not under(module, "channels"), (path.name, module)
                assert not under(module, "contracts") or under(module, *allowed), (path.name, module)


def test_only_the_settings_of_an_intent_know_the_model_adapter():
    """Risk: an intent comes to depend on the code that calls a provider, or gets a model again (ADR-0034)."""
    users = {
        str(path.relative_to(ROOT / "order_assistant"))
        for path in (ROOT / "order_assistant").rglob("*.py")
        if any(under(m, "shared.model_adapter") for m in resolved_imports(path, package_of(path)))
    }
    assert users == {"preorder/config.py", "voice/config.py"}


def test_contracts_import_no_producer_and_no_consumer():
    """Risk: a shared shape pulls in a channel or an intent, so the two depend on each other again."""
    for path in (ROOT / "contracts").rglob("*.py"):
        for module in resolved_imports(path, package_of(path)):
            assert not under(module, "channels", "order_assistant", "shared"), (path.name, module)

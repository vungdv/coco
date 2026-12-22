from dataclasses import dataclass, field
from pathlib import Path

import pytest
from opentelemetry import trace
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.handler import EventHandler
from assistant.voice import COMMAND_V1
from assistant.zalo import ORDER_MESSAGE_V1
from tests.fake_event_queue import events_of
from tests.zalo_answer import zalo_answer

SAMPLE = Path(__file__).resolve().parent / "data" / "input.jsonl"
EVENTS = [CloudEvent.model_validate(e) for e in events_of(SAMPLE)]
SPOKEN = next(e for e in EVENTS if e.type == COMMAND_V1)
ZALO = next(e for e in EVENTS if e.type == ORDER_MESSAGE_V1 and e.data.get("text", "").strip())
ADD_2 = zalo_answer("record_order", op="add", qty=2, date=None)
COMMAND = TextPart('{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}')
DECIDED = "record_order: op=add qty=2 date=2026-12-22 note=None multiple_orders=False"


@dataclass
class Recording:
    """The handler of one kind of event: it keeps each decision it is given, with the trace that was current, and says
    it did `done`."""

    done: str | None = "done"
    decisions: list[tuple[str, Decision, int]] = field(default_factory=list)

    def handle(self, event: CloudEvent, decision: Decision) -> str | None:
        self.decisions.append((event.id, decision, trace.get_current_span().get_span_context().trace_id))
        return self.done


def handler_answering(part: TextPart, zalo: Recording, voice: Recording | None = None) -> EventHandler:
    """A handler whose model gives this answer to every event, with these handlers for each kind."""
    model = FunctionModel(lambda messages, info: ModelResponse(parts=[part]))
    return EventHandler(model, {ORDER_MESSAGE_V1: zalo, COMMAND_V1: voice or Recording()})


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_the_decision_goes_to_the_handler_of_its_kind_and_both_are_printed() -> None:
    """Given a Zalo message the model reads as an order, when it is handled, then the Zalo handler gets the decision as
    the guard left it, and the printed line says what was decided and what was done: protects against a decision that
    is shown but never carried out, or carried out by the wrong kind's rules."""
    zalo, voice = Recording("stored"), Recording()

    printed = handler_answering(ADD_2, zalo, voice).handle(ZALO)

    assert [(event_id, str(decision)) for event_id, decision, _ in zalo.decisions] == [(ZALO.id, DECIDED)]
    assert voice.decisions == []
    assert printed == f"{DECIDED} -> stored"


def test_a_decision_nothing_is_done_with_is_printed_alone() -> None:
    """Given a spoken command whose handler does nothing with it, when it is handled, then only the decision is printed:
    protects against a line that says something was done when nothing was."""
    voice = Recording(done=None)

    printed = handler_answering(COMMAND, Recording(), voice).handle(SPOKEN)

    assert printed == "kitchen_command: customer='Mai' op=total qty=4"
    assert len(voice.decisions) == 1


def test_the_decision_is_carried_out_in_the_events_trace() -> None:
    """Given an event with a trace, when its decision is carried out, then that trace is current: protects against a
    call to the order book that cannot be found from the event."""
    zalo = Recording()

    handler_answering(ADD_2, zalo).handle(ZALO)

    assert ZALO.traceparent is not None
    assert f"{zalo.decisions[0][2]:032x}" == ZALO.traceparent.split("-")[1]


# --- error conditions -------------------------------------------------------------------------------------------------


def test_an_answer_that_is_no_decision_gets_no_usable_answer_and_nothing_is_done() -> None:
    """Given a model that answers in plain text instead of in the JSON schema, when a Zalo message is handled, then the
    line is "no usable answer" with the kind of error only, and no handler is called: protects the queue from an event
    the model never answers, and the customer's words from the printed line (Q-SEC-4)."""
    zalo = Recording()

    printed = handler_answering(TextPart("Dạ em ghi rồi ạ"), zalo).handle(ZALO)

    assert printed == "no usable answer: UnexpectedModelBehavior"
    assert zalo.decisions == []


def test_an_event_of_a_type_the_agent_does_not_read_gets_no_usable_answer() -> None:
    """Given an event of an unknown type, when it is handled, then the line is "no usable answer": protects the inbox
    from an event that would stop every later run."""
    unknown = SPOKEN.model_copy(update={"type": "intake.fax.page.v1"})

    assert handler_answering(TextPart("{}"), Recording()).handle(unknown) == "no usable answer: ValueError"


def test_a_model_that_cannot_be_asked_raises() -> None:
    """Given a model that cannot be asked (for real, Ollama is down), when an event is handled, then the error is
    raised, not turned into a line: protects a chef's command from being removed from the queue during an outage."""

    def fail(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise RuntimeError("the model is down")

    with pytest.raises(RuntimeError, match="the model is down"):
        EventHandler(FunctionModel(fail), {COMMAND_V1: Recording()}).handle(SPOKEN)


def test_a_handler_that_cannot_carry_out_the_decision_raises() -> None:
    """Given a kind's handler that fails (for real, the Order API answers 500), when an event is handled, then the error
    is raised: protects the event from being removed from the queue before its decision is carried out."""

    class Down(Recording):
        def handle(self, event: CloudEvent, decision: Decision) -> str | None:
            raise RuntimeError("order book: HTTP 500")

    with pytest.raises(RuntimeError, match="HTTP 500"):
        handler_answering(ADD_2, Down()).handle(ZALO)

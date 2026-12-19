"""One Zalo message through the `zalo` intent, as the worker does it (get_request, ask, plan), with
the outcome named by what happened: an order, an unclear message (a note, spec preorder 2.6) and its reason, not
an order, or a failure and its kind. Test support only."""

from __future__ import annotations

from dataclasses import dataclass, field

from assistant.events import FailureKind, Message, Op, Order
from assistant.order_assistant import ModelRequest, RetryableFailure
from assistant.order_assistant.preorder import PreorderIntent
from assistant.order_assistant.preorder.case import PreorderCase
from assistant.order_assistant.preorder.prompt import PreorderAnswer
from assistant.order_assistant.reading import read_line
from assistant.order_assistant.status import IntentStatus
from assistant.shared.model_adapter import ModelInvalid, ModelTimeout, ModelUnavailable


@dataclass(frozen=True)
class OrderExtracted:
    order: Order


@dataclass(frozen=True)
class Unclear:
    """A note: the message is not clear enough to be a valid line. `reason` is the line's `unclear`."""

    key: str
    reason: str
    order: Order | None = field(default=None, compare=False)


@dataclass(frozen=True)
class NotAnOrder:
    key: str
    reason: str


@dataclass(frozen=True)
class ExtractFailed:
    key: str
    kind: FailureKind
    reason: str = ""


@dataclass(frozen=True)
class Answer:
    """What a scripted model wrote: `record_order` or `ignore_message`, and the other keys."""

    is_order: bool
    args: dict = field(default_factory=dict)


class ScriptedPreorder(PreorderIntent):
    """The `zalo` intent with a model that gives one scripted answer (or error). Everything before and after the call
    is the real intent; it records what the call was asked about."""

    def __init__(self, out: Answer | Exception | None = None, **kwargs) -> None:
        super().__init__(self, IntentStatus("zalo"), **kwargs)  # it is its own model: `ask` below
        self.out, self.created, self.day, self.calls = out, None, None, 0

    def get_request(self, case: PreorderCase):
        step = super().get_request(case)
        if isinstance(step, ModelRequest):
            self.created, self.day = case.created, case.day
        return step

    def ask(self, query, instructions, prompt, *, timeout=None) -> PreorderAnswer:
        self.calls += 1
        if isinstance(self.out, Exception):
            raise self.out
        assert self.out is not None
        tool = "record_order" if self.out.is_order else "ignore_message"
        return PreorderAnswer.model_validate({"tool": tool, **self.out.args})


def extract_now(intent: PreorderIntent, message: Message) -> OrderExtracted | Unclear | NotAnOrder | ExtractFailed:
    case = PreorderCase.of(message)
    try:
        result = read_line(intent, case)
    except (ModelUnavailable, ModelTimeout, ModelInvalid) as error:
        result = intent.model_failed(case, error)
    except Exception as error:  # as the worker hands a bug to the intent
        result = intent.crashed(case, "read", False, error)
    if isinstance(result, Order) and result.unclear:
        assert result.op is Op.NOTE and result.qty is None
        return Unclear(result.key, result.unclear, result)
    if isinstance(result, Order):
        return OrderExtracted(result)
    assert result is not None
    reason = result.reason.removeprefix("extractor: ")
    if isinstance(result, RetryableFailure):
        return ExtractFailed(message.key, result.kind, reason)
    if result.status == "failed":
        return ExtractFailed(message.key, FailureKind.PERMANENT, reason)
    return NotAnOrder(message.key, result.reason)

"""One Zalo message through the `zalo` intent, as the worker does it (admit, then guard, ask, check, resolve), with
the outcome named by what happened: an order, not an order, or a failure and its kind. Test support only."""

from __future__ import annotations

from dataclasses import dataclass, field

from zalo_order_assistant.events import FailureKind, Message, Order
from zalo_order_assistant.order_assistant import RetryableFailure
from zalo_order_assistant.order_assistant.reading import read_line
from zalo_order_assistant.order_assistant.status import LaneStatus
from zalo_order_assistant.order_assistant.zalo import ZaloIntent
from zalo_order_assistant.order_assistant.zalo.case import ZaloCase
from zalo_order_assistant.order_assistant.zalo.prompt import ZaloAnswer
from zalo_order_assistant.shared.model_adapter import ModelInvalid, ModelTimeout, ModelUnavailable


@dataclass(frozen=True)
class OrderExtracted:
    order: Order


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


class ScriptedZalo(ZaloIntent):
    """The `zalo` intent with the model call replaced by one scripted answer (or error). Everything before and after
    the call is the real intent; it records what the call was asked about."""

    def __init__(self, out: Answer | Exception | None = None, **kwargs) -> None:
        super().__init__(None, LaneStatus("zalo"), **kwargs)  # type: ignore[arg-type]
        self.out, self.created, self.day, self.calls = out, None, None, 0

    def ask(self, case: ZaloCase, timeout: float | None) -> ZaloAnswer:
        self.created, self.day = case.created, case.day
        self.calls += 1
        if isinstance(self.out, Exception):
            raise self.out
        assert self.out is not None
        tool = "record_order" if self.out.is_order else "ignore_message"
        return ZaloAnswer.model_validate({"tool": tool, **self.out.args})


def extract_now(intent: ZaloIntent, message: Message) -> OrderExtracted | NotAnOrder | ExtractFailed:
    case = ZaloCase.of(message)
    result = intent.admit(case)
    if result is None:
        try:
            result = read_line(intent, case)
        except (ModelUnavailable, ModelTimeout, ModelInvalid) as error:
            result = intent.model_failed(case, error)
        except Exception as error:  # as the worker hands a bug to the intent
            result = intent.crashed(case, "read", False, error)
    if isinstance(result, Order):
        return OrderExtracted(result)
    assert result is not None
    reason = result.reason.removeprefix("extractor: ")
    if isinstance(result, RetryableFailure):
        return ExtractFailed(message.key, result.kind, reason)
    if result.status == "failed":
        return ExtractFailed(message.key, FailureKind.PERMANENT, reason)
    return NotAnOrder(message.key, result.reason)

"""The test cases: what the agent is given, and the answer a person says is right.

Each set is a Pydantic Evals dataset in `evals/cases/`. All of it is invented: the files are in git, so real chat never
goes in.
"""

import datetime as dt
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, cast

from pydantic import AwareDatetime
from pydantic_evals import Dataset

from assistant.decision import Decision, IgnoreMessage, KitchenCommand, NotACommand, RecordOrder
from assistant.event import CloudEvent
from assistant.order_book import AppliedLine, EarlierMessage, OpenOrder, OrderLine
from assistant.preorder import ZALO_MESSAGE_V1
from assistant.preorder.guard import KITCHEN_GROUP
from assistant.preorder.question import question as preorder_question
from assistant.question import Question
from assistant.vietnamese import VN_TZ
from assistant.voice import COMMAND_V1
from assistant.voice.question import question as voice_question

CASES = Path(__file__).parent / "cases"
SPOKEN_AT = datetime(2026, 11, 23, 10, tzinfo=VN_TZ)  # every command is for the day on the screen, a Monday
CUSTOMER = "zalo:case"


@dataclass(frozen=True)
class Order:
    """An open order the customer has when the message is read, as it stood then. `notes_only` is an order that chat
    opened, with a total of 0, which the model is never shown."""

    day: date
    total: int
    notes_only: bool = False
    messages: list[EarlierMessage] = field(default_factory=list)  # what the customer wrote before, and what it did


@dataclass(frozen=True)
class CaseOrders:
    """The order book a case is read with: it answers the case's open orders and takes no line. The evals grade the
    decision, never what is written."""

    orders: tuple[Order, ...] = ()

    def open_orders(self, customer_id: str, from_day: dt.date, as_of: dt.datetime) -> list[OpenOrder]:
        return [
            OpenOrder(o.day, o.total, 0 if o.notes_only else 1, tuple(o.messages))
            for o in self.orders
            if o.day >= from_day
        ]

    def add_line(self, line: OrderLine) -> AppliedLine:
        raise AssertionError("a case never writes to the order book")


@dataclass(frozen=True)
class ZaloMessage:
    text: str
    written: AwareDatetime
    # None: the message names no customer, so it is read without orders (preorder 4.13). A list, even an empty one:
    # the customer's open orders when the message was written.
    open_orders: list[Order] | None = None

    @property
    def words(self) -> str:
        return self.text

    @property
    def day(self) -> date | None:
        """The day in Vietnam the message was written."""
        return self.written.astimezone(VN_TZ).date()

    def event(self) -> CloudEvent:
        return CloudEvent(
            specversion="1.0",
            id="case",
            source="/evals",
            type=ZALO_MESSAGE_V1,
            time=self.written,
            subject=None if self.open_orders is None else CUSTOMER,
            data={"text": self.text, "sender": "Khách", "chat": {"kind": "group", "name": KITCHEN_GROUP}},
        )

    def question(self, event: CloudEvent) -> Question:
        return preorder_question(event)

    def order_book(self) -> CaseOrders:
        return CaseOrders(tuple(self.open_orders or ()))


@dataclass(frozen=True)
class SpokenCommand:
    transcript: str

    @property
    def words(self) -> str:
        return self.transcript

    @property
    def day(self) -> date | None:
        """A command is for the day on the screen, which the agent is not told."""
        return None

    def event(self) -> CloudEvent:
        return CloudEvent(
            specversion="1.0",
            id="case",
            source="/evals",
            type=COMMAND_V1,
            time=SPOKEN_AT,
            data={"transcript": self.transcript, "delivery_date": SPOKEN_AT.date().isoformat()},
        )

    def question(self, event: CloudEvent) -> Question:
        return voice_question(event)

    def order_book(self) -> CaseOrders:
        return CaseOrders()  # a spoken command loads nothing


@dataclass(frozen=True)
class NoUsableAnswer:
    """The run raised an error instead of deciding. `error` is the kind of error, never its message."""

    error: str

    def __str__(self) -> str:
        return f"no usable answer: {self.error}"


@dataclass(frozen=True)
class About[D: Decision]:
    """What a case is for (`tags`), and answers that are as good as the expected one."""

    tags: list[str]
    also_right: list[D] = field(default_factory=list)


Input = ZaloMessage | SpokenCommand
Answer = Decision | NoUsableAnswer

PreorderCases = Dataset[ZaloMessage, RecordOrder | IgnoreMessage | NoUsableAnswer, About[RecordOrder | IgnoreMessage]]
VoiceCases = Dataset[SpokenCommand, KitchenCommand | NotACommand | NoUsableAnswer, About[KitchenCommand | NotACommand]]

SETS: dict[str, type[PreorderCases] | type[VoiceCases]] = {
    "zalo-messages": PreorderCases,
    "zalo-held-out": PreorderCases,
    "voice-commands": VoiceCases,
    "voice-held-out": VoiceCases,
}


Cases = Dataset[Input, Answer, About[Any]]  # any set, once its file is read


def load(name: str) -> Cases:
    return cast(Cases, SETS[name].from_file(CASES / f"{name}.yaml"))

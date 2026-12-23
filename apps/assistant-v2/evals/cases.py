"""The test cases: what the agent is given, and the answer a person says is right.

Each set is a Pydantic Evals dataset in `evals/cases/`. All of it is invented: the files are in git, so real chat never
goes in.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, cast

from pydantic import AwareDatetime
from pydantic_evals import Dataset

from assistant.decision import Decision, IgnoreMessage, KitchenCommand, NotACommand, RecordOrder
from assistant.event import CloudEvent
from assistant.vietnamese import VN_TZ
from assistant.voice import COMMAND_V1
from assistant.zalo import ORDER_MESSAGE_V1
from assistant.zalo.guard import KITCHEN_GROUP

CASES = Path(__file__).parent / "cases"
SPOKEN_AT = datetime(2026, 11, 23, 10, tzinfo=VN_TZ)  # every command is for the day on the screen, a Monday


@dataclass(frozen=True)
class ZaloMessage:
    text: str
    written: AwareDatetime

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
            type=ORDER_MESSAGE_V1,
            time=self.written,
            data={"text": self.text, "sender": "Khách", "chat": {"kind": "group", "name": KITCHEN_GROUP}},
        )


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

ZaloCases = Dataset[ZaloMessage, RecordOrder | IgnoreMessage | NoUsableAnswer, About[RecordOrder | IgnoreMessage]]
VoiceCases = Dataset[SpokenCommand, KitchenCommand | NotACommand | NoUsableAnswer, About[KitchenCommand | NotACommand]]

SETS: dict[str, type[ZaloCases] | type[VoiceCases]] = {
    "zalo-messages": ZaloCases,
    "zalo-held-out": ZaloCases,
    "voice-commands": VoiceCases,
    "voice-held-out": VoiceCases,
}


Cases = Dataset[Input, Answer, About[Any]]  # any set, once its file is read


def load(name: str) -> Cases:
    return cast(Cases, SETS[name].from_file(CASES / f"{name}.yaml"))

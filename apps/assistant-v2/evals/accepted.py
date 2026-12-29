"""The last accepted result of each set: `evals/accepted/<set>.json`, one line for each case.

It holds the model's answers, not their grades. Whoever compares two results grades both with today's graders and right
answers, so a change to those never looks like a change in the model.
"""

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant import preorder, vietnamese, voice
from assistant.decision import Blocked, IgnoreMessage, KitchenCommand, NotACommand, RecordOrder
from assistant.turn import run_turn
from evals.cases import Answer, Cases, Input, NoUsableAnswer, SpokenCommand, ZaloMessage

ACCEPTED = Path(__file__).parent / "accepted"

KINDS: dict[str, type[Answer]] = {
    "record_order": RecordOrder,
    "ignore_message": IgnoreMessage,
    "kitchen_command": KitchenCommand,
    "not_a_command": NotACommand,
    "blocked": Blocked,
    "no_usable_answer": NoUsableAnswer,
}
INPUTS: TypeAdapter[Input] = TypeAdapter(ZaloMessage | SpokenCommand)


@dataclass(frozen=True)
class Answered:
    inputs: Input
    answer: Answer


@dataclass(frozen=True)
class Accepted:
    model: str
    asked: str  # the fingerprint of everything the model was asked
    answers: dict[str, Answered]  # by the name of the case

    def dump(self) -> str:
        lines = [f"    {_json(name)}: {_json(_case(a))}" for name, a in self.answers.items()]
        head = f'{{\n  "model": {_json(self.model)},\n  "asked": {_json(self.asked)},\n  "answers": {{\n'
        return head + ",\n".join(lines) + "\n  }\n}\n"

    @classmethod
    def parse(cls, text: str) -> "Accepted":
        raw = json.loads(text)
        answers = {}
        for name, case in raw["answers"].items():
            [(kind, fields)] = case["answer"].items()
            answers[name] = Answered(
                INPUTS.validate_python(case["inputs"]), TypeAdapter(KINDS[kind]).validate_python(fields)
            )
        return cls(raw["model"], raw["asked"], answers)


def load_accepted(name: str) -> Accepted | None:
    path = ACCEPTED / f"{name}.json"
    return Accepted.parse(path.read_text()) if path.exists() else None


def save_accepted(name: str, accepted: Accepted) -> None:
    ACCEPTED.mkdir(exist_ok=True)
    (ACCEPTED / f"{name}.json").write_text(accepted.dump())


# The modules of each kind that carry out a decision once it is made. They run after the turn, so no answer depends on
# them, and a change to them needs no new run of the model.
CARRY_OUT = ("handler.py", "lines.py", "command.py", "names.py", "outcome.py")


def fingerprint(cases: Cases) -> str:
    """Changes when an answer could: with the cases' inputs, the prompt, the tools, the settings, the code that decides
    after the model (each kind's answers and guard, and the Vietnamese words they match) or the version of Pydantic AI,
    which writes the request."""
    asked = [[case.name, _request(case.inputs)] for case in cases.cases]
    parts = [version("pydantic-ai-slim"), [path.read_text() for path in decision_code()], asked]
    return hashlib.sha256(_json(parts).encode()).hexdigest()


def decision_code() -> list[Path]:
    """The files whose code can change an answer: every module of each kind and of the Vietnamese words, but those that
    carry out a decision. A new module counts until it is named in `CARRY_OUT`, so the check can only ask too often."""
    packages = (preorder, voice, vietnamese)
    return sorted(p for pkg in packages for p in Path(pkg.__path__[0]).glob("*.py") if p.name not in CARRY_OUT)


def _request(inputs: Input) -> list[Any]:
    """What the agent sends the model for one case, caught just before it would be sent. A case the guard stops is
    never sent: then it is the guard's decision."""
    caught: list[Any] = []

    def catch(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        form = info.model_request_parameters
        caught.extend([info.instructions, [str(getattr(p, "content", "")) for m in messages for p in m.parts]])
        caught.extend([dict(info.model_settings or {}), form.output_mode, _schemas(form.output_tools)])
        caught.extend(_schemas([form.output_object] if form.output_object else []))
        raise _Caught

    try:
        return [str(run_turn(FunctionModel(catch), inputs.question, inputs.event(), inputs.order_book()))]
    except _Caught:
        return caught


class _Caught(Exception):
    pass


def _schemas(forms: Iterable[Any]) -> list[Any]:
    """Name, description and JSON schema of a tool, or of the object the model must answer with."""
    return [
        [f.name, f.description, f.strict, getattr(f, "parameters_json_schema", None) or getattr(f, "json_schema", None)]
        for f in forms
    ]


def _case(answered: Answered) -> dict[str, Any]:
    kind, form = next((k, form) for k, form in KINDS.items() if isinstance(answered.answer, form))
    # The words of a note are not graded, and would only make two results look different.
    fields = TypeAdapter[Any](form).dump_python(answered.answer, mode="json", exclude_defaults=True, exclude={"note"})
    return {"inputs": INPUTS.dump_python(answered.inputs, mode="json"), "answer": {kind: fields}}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)

"""Two results of one set, case by case: what was fixed, and what broke."""

from collections import Counter
from dataclasses import dataclass

from evals.accepted import Accepted, Answered
from evals.cases import Cases
from evals.graders import Result, grade


@dataclass(frozen=True)
class Change:
    case: str
    words: str
    before: Result
    now: Result

    @property
    def kind(self) -> str:
        if self.now == "wrong action":
            return "**new wrong action**"
        if self.before == "right":
            return "broken"
        return "fixed" if self.now == "right" else "changed"


ORDER = ["**new wrong action**", "broken", "changed", "fixed"]  # what a person must look at comes first


@dataclass(frozen=True)
class Comparison:
    changes: list[Change]
    added: dict[str, Result]  # cases with nothing to compare with: new, or asked in other words
    removed: list[str]

    @property
    def new_wrong_actions(self) -> int:
        return sum(change.now == "wrong action" for change in self.changes)


def compare(cases: Cases, before: Accepted, now: Accepted) -> Comparison:
    changes, added = [], {}
    for case in cases.cases:
        assert case.name is not None and case.expected_output is not None and case.metadata is not None
        right = (case.expected_output, *case.metadata.also_right)

        def graded(answered: Answered, right: tuple = right) -> Result:
            return grade(answered.answer, right, answered.inputs.day)

        after, earlier = now.answers[case.name], before.answers.get(case.name)
        if earlier is None or earlier.inputs != after.inputs:
            added[case.name] = graded(after)
        elif graded(earlier) != graded(after):
            changes.append(Change(case.name, case.inputs.words, graded(earlier), graded(after)))
    changes.sort(key=lambda change: ORDER.index(change.kind))
    return Comparison(changes, added, [name for name in before.answers if name not in now.answers])


def render(name: str, found: Comparison) -> str:
    kinds = Counter(change.kind for change in found.changes)
    lines = [f"### {name}, compared with the accepted result", ""]
    lines += [", ".join(f"{kinds[kind]} {kind}" for kind in ORDER)]
    if found.changes:
        lines += ["", "| Case | Input | Before | Now | |", "| --- | --- | --- | --- | --- |"]
        lines += [
            f"| {c.case} | {c.words.replace('|', chr(92) + '|')} | {c.before} | {c.now} | {c.kind} |"
            for c in found.changes
        ]
    if found.added:
        results = ", ".join(f"{case} ({result})" for case, result in found.added.items())
        lines += ["", f"Nothing to compare with: {results}"]
    if found.removed:
        lines += ["", f"Removed: {', '.join(found.removed)}"]
    return "\n".join(lines) + "\n"

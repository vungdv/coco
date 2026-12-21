"""The report of one set: every measure, then every miss."""

from collections import Counter
from statistics import mean, median
from typing import Any

from pydantic_evals.reporting import EvaluationReport, ReportCase

from assistant.decision import Blocked
from evals.cases import About, Answer, Input

Report = EvaluationReport[Input, Answer, About[Any]]
Row = ReportCase[Input, Answer, About[Any]]


def render(report: Report, model: str) -> str:
    rows = report.cases
    misses = [r for r in rows if result_of(r) != "right"]
    lines = [f"## {report.name}: {len(rows)} cases, {model}", "", "| Measure | Result |", "| --- | --- |"]
    lines += [f"| {name} | {value} |" for name, value in measures(rows)]
    lines += ["", f"### Misses: {len(misses)}", ""]
    if misses:
        lines += ["| Case | Tags | Input | Right answer | Got | Result |", "| --- | --- | --- | --- | --- | --- |"]
        lines += [_miss(r) for r in misses]
    return "\n".join(lines) + "\n"


def measures(rows: list[Row]) -> list[tuple[str, str]]:
    """In the order of docs/architecture/agent-evals.md: the most important first."""
    results = Counter(result_of(r) for r in rows)
    seconds = sorted(r.task_duration for r in rows)
    found = [
        ("Fully right", share(results["right"], len(rows))),
        ("**Wrong actions**", f"**{results['wrong action']}**"),
        ("Missed orders and commands", str(results["missed"])),
        ("No usable answer", str(results["no usable answer"])),
        ("False alarms", str(results["false alarm"])),
        ("Not an order or command, but for another reason", str(results["wrong reason"])),
    ]
    blocked = [r for r in rows if isinstance(r.output, Blocked)]
    if blocked:
        missed = sum(result_of(r) == "missed" for r in blocked)
        found.append(("Blocked by the guard", f"{len(blocked)}, of which {missed} should have changed an order"))
    for part in ("operation", "quantity", "day", "customer"):
        graded = [r.assertions[part].value for r in rows if part in r.assertions]
        if graded:
            found.append((f"Right {part}, where an order was read", share(sum(graded), len(graded))))
    found.append(("Seconds for each case", f"median {median(seconds):.1f}, slowest 5% from {_slowest(seconds):.1f}"))
    tokens = [(r.metrics["input_tokens"], r.metrics["output_tokens"]) for r in rows if "output_tokens" in r.metrics]
    if tokens:
        found.append(
            ("Tokens for each case", f"{mean(t[0] for t in tokens):.0f} in, {mean(t[1] for t in tokens):.0f} out")
        )
    return found


def result_of(row: Row) -> str:
    return row.labels["result"].value


def share(count: int, of: int) -> str:
    return f"{count} of {of} ({count / of:.0%})"


def _slowest(seconds: list[float]) -> float:
    return seconds[min(int(len(seconds) * 0.95), len(seconds) - 1)]


def _miss(row: Row) -> str:
    assert row.metadata is not None
    right = " or ".join(str(r) for r in (row.expected_output, *row.metadata.also_right))
    cells = [row.name, ", ".join(row.metadata.tags), row.inputs.words, right, str(row.output), result_of(row)]
    return "| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |"

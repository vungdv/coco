"""`uv run python -m evals [set ...]`: asks the real model about every case, and prints a report for each set and what
changed since the accepted result. It fails when there is a new wrong action. `--accept` saves the new result."""

import argparse
import sys

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from pydantic_ai import Agent, InstrumentationSettings, UnexpectedModelBehavior
from pydantic_ai.models import Model

from assistant.cli import model_from_env
from assistant.turn import run_turn
from evals.accepted import Accepted, Answered, fingerprint, load_accepted, save_accepted
from evals.cases import SETS, Answer, Input, NoUsableAnswer, load
from evals.compare import compare
from evals.compare import render as render_comparison
from evals.graders import Grade
from evals.report import Report, render


def evaluate(name: str, model: Model) -> Report:
    """Run every case of a set. Raises when a case could not be run at all, for example because the model is down."""

    def answer(case: Input) -> Answer:
        try:
            return run_turn(model, case.question, case.event(), case.order_book())
        except (UnexpectedModelBehavior, ValueError) as error:  # the model answered, but not with a decision
            return NoUsableAnswer(type(error).__name__)

    dataset = load(name)
    dataset.add_evaluator(Grade())
    # One case at a time: the local model answers one request at a time, so more would only spoil the times.
    report = dataset.evaluate_sync(answer, name=name, max_concurrency=1, progress=sys.stdout.isatty())
    if report.failures:
        first = report.failures[0]
        raise RuntimeError(f"{len(report.failures)} cases of {name} did not run. {first.name}: {first.error_message}")
    return report


def release(name: str, report: Report, model: str, accept: bool) -> bool:
    """Compare a report with the accepted result, and save it when asked. False when it has a new wrong action, which
    is never saved."""
    cases, before = load(name), load_accepted(name)
    now = Accepted(model, fingerprint(cases), {r.name: Answered(r.inputs, r.output) for r in report.cases})
    if before is not None:
        found = compare(cases, before, now)
        print(render_comparison(name, found), flush=True)
        if found.new_wrong_actions:
            return False
    if accept:
        save_accepted(name, now)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m evals", description="Check the real model on the test cases.")
    parser.add_argument("sets", nargs="*", help=f"which sets to run: {', '.join(SETS)} (default: all)")
    parser.add_argument("--accept", action="store_true", help="save the answers as the accepted result")
    args = parser.parse_args()
    names = args.sets or list(SETS)
    if unknown := set(names) - set(SETS):
        parser.error(f"no such set: {', '.join(sorted(unknown))}")

    # Pydantic Evals reads the tokens from the agent's spans. They stay in this process: nothing exports them.
    trace.set_tracer_provider(TracerProvider())
    Agent.instrument_all(InstrumentationSettings(include_content=False))
    failed = []
    for name in names:
        # A model for each set: each set runs in an event loop of its own, and a model's open connection works only in
        # the loop that made it.
        model = model_from_env()
        report = evaluate(name, model)
        print(render(report, model.model_name), flush=True)
        if not release(name, report, model.model_name, args.accept):
            failed.append(name)
    if failed:
        sys.exit(f"New wrong actions in {', '.join(failed)}. Nothing was saved for them.")


if __name__ == "__main__":
    main()

"""`uv run python -m evals [set ...]`: asks the real model about every case, and prints a report for each set."""

import argparse
import sys

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from pydantic_ai import Agent, InstrumentationSettings, UnexpectedModelBehavior
from pydantic_ai.models import Model

from assistant.main import model_from_env
from assistant.turn import run_turn
from evals.cases import SETS, Answer, Input, NoUsableAnswer, load
from evals.graders import Grade
from evals.report import Report, render


def evaluate(name: str, model: Model) -> Report:
    """Run every case of a set. Raises when a case could not be run at all, for example because the model is down."""

    def answer(case: Input) -> Answer:
        try:
            return run_turn(model, case.event())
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


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m evals", description="Check the real model on the test cases.")
    parser.add_argument("sets", nargs="*", help=f"which sets to run: {', '.join(SETS)} (default: all)")
    names = parser.parse_args().sets or list(SETS)
    if unknown := set(names) - set(SETS):
        parser.error(f"no such set: {', '.join(sorted(unknown))}")

    # Pydantic Evals reads the tokens from the agent's spans. They stay in this process: nothing exports them.
    trace.set_tracer_provider(TracerProvider())
    Agent.instrument_all(InstrumentationSettings(include_content=False))
    model = model_from_env()
    for name in names:
        print(render(evaluate(name, model), model.model_name), flush=True)


if __name__ == "__main__":
    main()

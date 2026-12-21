"""`uv run python -m evals.check <commit>`: may this version be released? It asks no model, so CI can run it.

It fails when the accepted results are not those of this prompt, these tools and these cases, or when they hold a wrong
action that the accepted results of `<commit>` do not. It prints every other change, for a person to accept.
"""

import argparse
import subprocess
import sys

from assistant.main import model_from_env
from evals.accepted import ACCEPTED, Accepted, fingerprint, load_accepted
from evals.cases import SETS, load
from evals.compare import compare, render


def accepted_at(commit: str, name: str) -> Accepted | None:
    """The accepted result a commit holds, or None when it has none. Raises when there is no such commit."""

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=ACCEPTED.parent, check=True, capture_output=True, text=True).stdout

    path = f"accepted/{name}.json"
    return Accepted.parse(git("show", f"{commit}:./{path}")) if git("ls-tree", "--name-only", commit, path) else None


def check(name: str, commit: str) -> tuple[str, list[str]]:
    """The comparison to print, and why this set may not be released."""
    cases, now, model = load(name), load_accepted(name), model_from_env().model_name
    if now is None:
        return "", [f"{name} has no accepted result"]
    if now.asked != fingerprint(cases):
        return "", [f"{name}: the prompt, tools, settings, cases or Pydantic AI changed after the accepted result"]
    if now.model != model:
        return "", [f"{name}: the accepted result is of {now.model}, but the assistant uses {model}"]
    before = accepted_at(commit, name)
    if before is None:
        return f"### {name}: the first accepted result\n", []
    found = compare(cases, before, now)
    wrong = found.new_wrong_actions
    return render(name, found), [f"{name}: new wrong actions: {wrong}"] if wrong else []


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m evals.check", description="Check the accepted results.")
    parser.add_argument("commit", help="what to compare with, for example origin/main")
    commit = parser.parse_args().commit
    problems: list[str] = []
    for name in SETS:
        comparison, found = check(name, commit)
        print(comparison)
        problems += found
    for problem in problems:
        print(f"- FAILED: {problem}")
    if problems:
        print("\nTo ask the model again and accept its answers: `uv run python -m evals --accept`")
        sys.exit(1)


if __name__ == "__main__":
    main()

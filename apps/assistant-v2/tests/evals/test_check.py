"""The check CI runs, in a git repo of its own."""

import subprocess
import sys
from pathlib import Path

import pytest

from assistant.decision import IgnoreMessage, RecordOrder
from evals import accepted, check
from evals.accepted import Accepted, Answered, fingerprint, save_accepted
from evals.cases import Answer, load

SET = "zalo-held-out"
MODEL = "qwen2.5:7b-instruct"


@pytest.fixture(autouse=True)
def repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.setattr(accepted, "ACCEPTED", tmp_path / "accepted")
    monkeypatch.setattr(check, "ACCEPTED", tmp_path / "accepted")
    monkeypatch.setattr(check, "SETS", [SET])
    git(tmp_path, "init", "-q")
    commit(tmp_path)
    return tmp_path


def git(repo: Path, *args: str) -> None:
    who = ["-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *who, *args], cwd=repo, check=True)


def commit(repo: Path) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "result")


def accept(answer: Answer, model: str = MODEL, asked: str | None = None) -> None:
    cases = load(SET)
    answers = {c.name: Answered(c.inputs, answer) for c in cases.cases if c.name}
    save_accepted(SET, Accepted(model, asked or fingerprint(cases), answers))


def run(monkeypatch: pytest.MonkeyPatch, commit: str = "HEAD") -> None:
    monkeypatch.setattr(sys, "argv", ["check", commit])
    check.main()


def test_an_unchanged_result_passes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], repo: Path
) -> None:
    """Given the accepted result of this version, when it is the one already released, then the check passes: protects
    against blocking a change that does not touch the agent."""
    accept(IgnoreMessage(reason="chat"))
    commit(repo)

    run(monkeypatch)

    assert "0 **new wrong action**" in capsys.readouterr().out


def test_the_first_accepted_result_passes(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Given a commit with no accepted result, when the first one is checked, then it passes: there is nothing yet
    that it could break."""
    accept(IgnoreMessage(reason="chat"))

    run(monkeypatch)

    assert "the first accepted result" in capsys.readouterr().out


def test_a_new_wrong_action_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], repo: Path
) -> None:
    """Given a released result, when the new one adds wrong actions, then the check fails and lists them: protects
    against a file that was saved without the command's own check."""
    accept(IgnoreMessage(reason="chat"))
    commit(repo)
    accept(RecordOrder(op="add", qty=50))

    with pytest.raises(SystemExit):
        run(monkeypatch)

    assert "FAILED: zalo-held-out: new wrong actions" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("model", "asked", "reason"),
    [(MODEL, "another prompt", "changed after the accepted result"), ("qwen3:4b", None, "is of qwen3:4b")],
)
def test_a_result_of_another_version_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], model: str, asked: str | None, reason: str
) -> None:
    """Given a result of another prompt or model, when it is checked, then it fails: protects against releasing a
    version that was never tried."""
    accept(IgnoreMessage(reason="chat"), model, asked)

    with pytest.raises(SystemExit):
        run(monkeypatch)

    assert reason in capsys.readouterr().out


def test_no_accepted_result_fails(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Given a set nobody ran, when it is checked, then it fails: protects against a new set that is never checked."""
    with pytest.raises(SystemExit):
        run(monkeypatch)

    assert "zalo-held-out has no accepted result" in capsys.readouterr().out


def test_an_unknown_commit_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Given a commit git does not have, when the check runs, then it stops: protects against a comparison that is
    skipped because CI fetched too little history."""
    accept(IgnoreMessage(reason="chat"))

    with pytest.raises(subprocess.CalledProcessError):
        run(monkeypatch, "no-such-commit")

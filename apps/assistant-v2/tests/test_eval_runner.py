"""The script that starts the GitHub runner, with fake `gh`, `docker` and `curl`: nothing is registered or started."""

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "eval-runner.sh"

GH = """#!/bin/sh
case "$*" in
  *nameWithOwner*) echo owner/repo ;;
  *approval*) echo "$FAKE_POLICY" ;;
  *registration-token*) echo secret-token ;;
esac
"""
# `docker info` only answers; `docker run` records its arguments and whether the token was in its environment.
DOCKER = """#!/bin/sh
[ "$1" = info ] && exit 0
printf '%s\\n' "$@" > "$FAKE_OUT"
echo "token in environment: $RUNNER_TOKEN" >> "$FAKE_OUT"
"""
PASS_ON = '#!/bin/sh\nshift\nexec "$@"\n'  # caffeinate -i <command>


def start(tmp_path: Path, policy: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    for name, body in {"gh": GH, "docker": DOCKER, "curl": "#!/bin/sh\n", "caffeinate": PASS_ON}.items():
        (tmp_path / name).write_text(body)
        (tmp_path / name).chmod(0o755)
    out = tmp_path / "docker-run"
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "FAKE_POLICY": policy, "FAKE_OUT": str(out)}
    return subprocess.run([SCRIPT], env=env, capture_output=True, text=True, timeout=30), out


def test_given_every_outside_pull_request_needs_approval_then_a_closed_container_starts(tmp_path: Path) -> None:
    """Risk: a job reads the developer's files, controls Docker, or steals the token that registers runners."""
    result, out = start(tmp_path, "all_external_contributors")

    assert result.returncode == 0, result.stderr
    arguments, _, environment = out.read_text().partition("token in environment: ")
    assert environment.strip() == "secret-token"
    assert "secret-token" not in arguments
    lines = arguments.splitlines()
    assert "--ephemeral" in arguments and "unset RUNNER_TOKEN" in arguments
    assert lines[lines.index("--cap-drop") + 1] == "ALL"
    assert not {"-v", "--volume", "--mount", "--privileged"} & set(lines)
    assert "docker.sock" not in arguments


def test_given_some_outside_pull_requests_run_without_approval_then_it_refuses_to_start(tmp_path: Path) -> None:
    """Risk: a stranger's pull request runs its own code on the developer's computer."""
    result, out = start(tmp_path, "first_time_contributors")

    assert result.returncode == 1
    assert "approval_policy=all_external_contributors" in result.stderr
    assert not out.exists()

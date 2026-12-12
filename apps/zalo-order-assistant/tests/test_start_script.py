"""start.sh checks the local model provider only for a use routed to it (spec zalo-intake 9.1, 9.2).

The script runs for real with stub `uv`, `playwright-cli` and `curl` on PATH: the stubs record what was called, and
`curl` can be told to fail, which stands for "Ollama is not running".
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "start.sh"
BASE_ENV = "SUPABASE_URL=https://x.supabase.co\nSUPABASE_API_KEY=k\n"


def run_start(
    tmp_path: Path, env_file: str, ollama_up: bool, base_env: str = BASE_ENV
) -> subprocess.CompletedProcess[str]:
    app, bin_dir = tmp_path / "app", tmp_path / "bin"
    app.mkdir()
    bin_dir.mkdir()
    shutil.copy(SCRIPT, app / "start.sh")
    (app / ".env").write_text(base_env + env_file)
    for name, body in {
        "uv": 'echo "uv $*" >> "$CALLS"',
        "playwright-cli": "true",
        "curl": f'echo "curl $*" >> "$CALLS"; exit {0 if ollama_up else 7}',
    }.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "CALLS": str(tmp_path / "calls")}
    return subprocess.run(["bash", str(app / "start.sh")], capture_output=True, text=True, env=env, cwd=tmp_path)


def calls(tmp_path: Path) -> str:
    f = tmp_path / "calls"
    return f.read_text() if f.exists() else ""


def test_given_no_provider_named_when_ollama_is_down_then_it_refuses_and_names_ollama(tmp_path):
    r = run_start(tmp_path, "", ollama_up=False)  # 9.2: local is the default, so it must be checked
    assert r.returncode == 1
    assert "Ollama is not reachable at http://localhost:11434" in r.stderr
    assert "uv run" not in calls(tmp_path)


def test_given_local_provider_when_ollama_is_up_then_the_assistant_starts(tmp_path):
    r = run_start(tmp_path, "LLM_PROVIDER=ollama  # local\nOLLAMA_URL=http://h:1\n", ollama_up=True)
    assert r.returncode == 0
    assert "curl -fsS -m 3 http://h:1/api/tags" in calls(tmp_path)
    assert "uv run zalo-order-assistant" in calls(tmp_path)


def test_given_hosted_zalo_and_voice_off_when_ollama_is_down_then_it_starts_without_checking(tmp_path):
    r = run_start(tmp_path, "LLM_PROVIDER=cloudflare\nVOICE_COMMANDS=0\n", ollama_up=False)
    assert r.returncode == 0
    assert "curl" not in calls(tmp_path)  # a hosted use needs no local model
    assert "uv run zalo-order-assistant" in calls(tmp_path)


def test_given_hosted_zalo_and_voice_on_with_default_provider_then_ollama_is_checked(tmp_path):
    r = run_start(tmp_path, "LLM_PROVIDER=cloudflare\nVOICE_COMMANDS=1\n", ollama_up=False)
    assert r.returncode == 1  # voice stays local
    assert "Ollama is not reachable" in r.stderr


def test_given_voice_on_and_voice_provider_hosted_then_ollama_is_not_checked(tmp_path):
    env = "LLM_PROVIDER=cloudflare\nVOICE_COMMANDS=1\nVOICE_LLM_PROVIDER=cloudflare\n"
    r = run_start(tmp_path, env, ollama_up=False)
    assert r.returncode == 0 and "curl" not in calls(tmp_path)


def test_given_hosted_voice_and_local_zalo_then_ollama_is_checked_for_zalo(tmp_path):
    env = "LLM_PROVIDER=ollama\nVOICE_COMMANDS=1\nVOICE_LLM_PROVIDER=cloudflare\n"
    r = run_start(tmp_path, env, ollama_up=False)
    assert r.returncode == 1 and "Ollama is not reachable" in r.stderr


def test_given_hosted_voice_but_voice_off_and_hosted_zalo_then_ollama_is_not_checked(tmp_path):
    env = "LLM_PROVIDER=cloudflare\nVOICE_COMMANDS=0\nVOICE_LLM_PROVIDER=cloudflare\n"
    assert run_start(tmp_path, env, ollama_up=False).returncode == 0


def test_given_hosted_zalo_and_local_voice_off_then_voice_provider_is_ignored(tmp_path):
    env = "LLM_PROVIDER=cloudflare\nVOICE_COMMANDS=0\nVOICE_LLM_PROVIDER=ollama\n"
    assert run_start(tmp_path, env, ollama_up=False).returncode == 0


def test_given_a_mistyped_provider_then_start_sh_leaves_the_refusal_to_the_assistant(tmp_path):
    r = run_start(tmp_path, "LLM_PROVIDER=gpt\n", ollama_up=False)
    assert r.returncode == 0  # 9.3: the Assistant exits 2 naming LLM_PROVIDER; no misleading Ollama message here
    assert "uv run zalo-order-assistant" in calls(tmp_path)


@pytest.mark.parametrize("missing", ["SUPABASE_URL", "SUPABASE_API_KEY"])
def test_given_supabase_setting_missing_then_it_refuses_naming_it(tmp_path, missing):
    base = "".join(line + "\n" for line in BASE_ENV.splitlines() if not line.startswith(missing))
    r = run_start(tmp_path, "", ollama_up=True, base_env=base)
    assert r.returncode == 1 and missing in r.stderr


@pytest.mark.parametrize(
    ("env", "checks_ollama"),
    [
        ("LLM_PROVIDER=ollama\nLLM_PROVIDER=cloudflare\n", False),  # last value wins
        ("LLM_PROVIDER=cloudflare\nLLM_PROVIDER=ollama\n", True),
        ('LLM_PROVIDER="cloudflare"\n', False),  # double quotes stripped
        ("LLM_PROVIDER='cloudflare'\n", False),  # single quotes stripped
        ("LLM_PROVIDER='ollama'\n", True),
        ("LLM_PROVIDER=Cloudflare\n", False),  # case folded
        ("LLM_PROVIDER=OLLAMA\n", True),
    ],
)
def test_given_zalo_provider_written_in_a_dotenv_shape_then_it_is_read_as_python_dotenv_would(
    tmp_path, env, checks_ollama
):
    r = run_start(tmp_path, env, ollama_up=True)
    assert r.returncode == 0
    assert ("curl" in calls(tmp_path)) is checks_ollama  # a misread value would skip or add the Ollama check


@pytest.mark.parametrize("flag", ["1", "TRUE", "yes", "on", "On", '"1"', "'yes'"])
def test_given_voice_flag_written_as_on_with_hosted_zalo_then_ollama_is_checked(tmp_path, flag):
    r = run_start(tmp_path, f"LLM_PROVIDER=cloudflare\nVOICE_COMMANDS={flag}\n", ollama_up=False)
    assert r.returncode == 1  # voice is on and local, so an unrecognised flag value would wrongly skip this
    assert "Ollama is not reachable" in r.stderr


@pytest.mark.parametrize("flag", ["0", "false", "no", "off"])
def test_given_voice_flag_written_as_off_with_hosted_zalo_then_ollama_is_not_checked(tmp_path, flag):
    assert run_start(tmp_path, f"LLM_PROVIDER=cloudflare\nVOICE_COMMANDS={flag}\n", ollama_up=False).returncode == 0


def test_start_sh_is_executable():
    assert os.access(SCRIPT, os.X_OK)

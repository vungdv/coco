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


def run_start(tmp_path: Path, env_file: str, ollama_up: bool) -> subprocess.CompletedProcess[str]:
    app, bin_dir = tmp_path / "app", tmp_path / "bin"
    app.mkdir()
    bin_dir.mkdir()
    shutil.copy(SCRIPT, app / "start.sh")
    (app / ".env").write_text(BASE_ENV + env_file)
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
    assert r.returncode == 1  # voice stays local unless VOICE_LLM_PROVIDER says otherwise
    assert "Ollama is not reachable" in r.stderr


def test_given_both_uses_hosted_when_ollama_is_down_then_it_starts(tmp_path):
    env = "LLM_PROVIDER=cloudflare\nVOICE_COMMANDS=1\nVOICE_LLM_PROVIDER=cloudflare\n"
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
    app = tmp_path / "app"
    r = run_start(tmp_path, "", ollama_up=True)
    assert r.returncode == 0
    env_text = (app / ".env").read_text().replace(f"{missing}=", f"#{missing}=")
    (app / ".env").write_text(env_text)
    r = subprocess.run(
        ["bash", str(app / "start.sh")],
        capture_output=True,
        text=True,
        env={"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "CALLS": str(tmp_path / "calls")},
    )
    assert r.returncode == 1 and missing in r.stderr


def test_start_sh_is_executable():
    assert os.access(SCRIPT, os.X_OK)

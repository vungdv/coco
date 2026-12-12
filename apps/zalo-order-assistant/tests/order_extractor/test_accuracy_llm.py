"""Fixture set against the real local model (T4). Run with `uv run pytest -m llm`. No pass mark yet (risk R2)."""

import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import extractor_accuracy  # noqa: E402
from extractor_accuracy import evaluate, load_cases, report, summary  # noqa: E402


def test_fixture_set_has_60_plus_cases_with_counter_examples():
    cases = load_cases()
    texts = {c["text"] for c in cases}
    assert len(cases) >= 60
    assert {
        "đã nhận 2 phần rồi nhé",
        "cho mình 2 phần cái kia",
        "bên kia còn 2 phần không chị",
        "31/11 2 phần",
        "28/11 2 phần",
        "mai nhé, trưa mai 2 phần",
    } <= texts


def test_given_provider_flag_for_hosted_without_token_then_the_script_names_the_missing_setting(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["extractor_accuracy.py", "--provider", "cloudflare"])
    monkeypatch.setattr(extractor_accuracy, "load_dotenv", lambda: None)
    monkeypatch.setenv("LLM_PROVIDER", "ollama")  # the flag wins over the environment
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a")
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    with pytest.raises(ValueError, match="CLOUDFLARE_API_TOKEN"):
        extractor_accuracy.main()


@pytest.mark.parametrize(
    ("provider", "name"),
    [("ollama", "extractor-accuracy.md"), ("cloudflare", "extractor-accuracy-cloudflare.md")],
)
def test_given_no_out_then_a_hosted_run_never_targets_the_local_baseline_report(provider, name):
    assert Path(extractor_accuracy.default_out(provider)).name == name


def test_report_names_the_provider_it_measured():
    row = {"id": 1, "text": "t", "created": "2026-12-01", "expect": {"order": False, "why": "x"}, "seconds": 1.0}
    row.update(ok=True, ok_class=True, ok_op=True, ok_qty=True, ok_date=True, got="g")
    assert "Provider `cloudflare`, model `m`" in report([row], "m", "l", "cloudflare")


@pytest.mark.llm
def test_accuracy_against_local_model():
    try:
        requests.get("http://localhost:11434/api/tags", timeout=2)
    except requests.RequestException:
        pytest.skip("Ollama is not running")
    rows = evaluate()
    print(summary(rows))
    assert all(not r["got"].startswith("FAILED") for r in rows)

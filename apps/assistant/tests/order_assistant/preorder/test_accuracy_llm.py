"""Fixture set against the real local model (T4). Run with `uv run pytest -m llm`. No pass mark yet (risk R2)."""

import sys
from datetime import date
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
import extractor_accuracy  # noqa: E402
from extractor_accuracy import evaluate, load_cases, report, summary  # noqa: E402

from tests.order_assistant.preorder.reading import Answer, ScriptedPreorder  # noqa: E402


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


def test_given_a_fixture_case_when_the_script_reads_it_then_the_case_has_its_created_day_as_open_builds_it():
    """The accuracy script builds its case as `open()` does, with the created day, and reads it: no model needed."""
    intent = ScriptedPreorder(Answer(True, {"qty": 2}))
    case = next(c for c in load_cases() if c["id"] == 3)  # "mai lấy 2 phần", created 2026-11-23: 2 for the 24th
    row = extractor_accuracy.run_case(intent, intent, case)
    assert intent.created == date(2026, 11, 23)
    assert row["got"] == "add qty=2 date=2026-11-24"
    assert row["ok"]


def test_given_a_message_the_model_rejects_when_scored_then_its_unclear_note_counts_as_not_an_order_2_6():
    """Risk: since every message is a line (spec preorder 2.6), a correct "not an order" is scored as wrong, and the
    report shows a fall in accuracy the model did not make."""
    intent = ScriptedPreorder(Answer(False, {"reason": "receipt"}))
    case = {"id": 0, "text": "đã nhận 2 phần rồi nhé", "created": "2026-11-23T09:15:00+07:00"}
    row = extractor_accuracy.run_case(intent, intent, {**case, "expect": {"order": False}})
    assert row["got"] == "not an order (model: receipt)" and row["ok"]


def test_given_a_real_note_when_scored_then_it_is_an_order_not_an_unclear_one():
    intent = ScriptedPreorder(Answer(True, {"op": "note"}))
    expect = {"order": True, "op": "note", "qty": None, "date": None}
    row = extractor_accuracy.run_case(
        intent, intent, {"id": 0, "text": "nhớ để ít cơm nhé", "created": "2026-11-23T09:15:00+07:00", "expect": expect}
    )
    assert row["got"] == "note qty=None date=2026-11-23" and row["ok"]


@pytest.mark.llm
def test_accuracy_against_local_model():
    try:
        requests.get("http://localhost:11434/api/tags", timeout=2)
    except requests.RequestException:
        pytest.skip("Ollama is not running")
    rows = evaluate()
    print(summary(rows))
    assert all(not r["got"].startswith("FAILED") for r in rows)

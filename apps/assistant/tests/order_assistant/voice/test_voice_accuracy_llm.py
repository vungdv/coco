"""The whole understanding path with the real local model over the fixture set (spec v3 §8).

Run: uv run pytest -m llm tests/voice_commands. Writes reports/voice-accuracy-v3.md.
Pass bar: 0 wrong actions, and at least 95% of the commands that should work are done.
"""

import json
import os
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import pytest

from assistant.contracts.model import ModelInvalid
from assistant.contracts.voice_command import Command, DayOrder
from assistant.events import VN_TZ, Order
from assistant.order_assistant.reading import read_line
from assistant.order_assistant.status import IntentStatus
from assistant.order_assistant.voice import VoiceIntent
from assistant.order_assistant.voice.case import VoiceCase
from assistant.shared.model_adapter import ModelRuntime, ModelSettings

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from extractor_accuracy import StrictAnswers  # noqa: E402

ROOT = Path(__file__).parents[3]
MODEL = os.environ.get("VOICE_OLLAMA_MODEL") or "qwen2.5:7b-instruct"
# How the answer is asked for: "prompted" (the Assistant's) or "native", only to compare the two (step 3).
MODE = os.environ.get("VOICE_ANSWER_MODE") or "prompted"


def run(intent, model, case, orders):
    command = Command("c", case["transcript"], "2026-11-28", datetime(2026, 11, 28, 9, tzinfo=VN_TZ), orders)
    voice_case = VoiceCase(command)
    try:
        read = read_line(intent, voice_case, model)
    except ModelInvalid as error:
        read = intent.model_failed(voice_case, error)
    if not isinstance(read, Order):
        return {"outcome": "failed", "error": read.reason}
    return {"outcome": "done", "op": read.op.value, "qty": read.qty, "customer_id": read.customer_id}


@pytest.mark.llm
def test_voice_accuracy():
    cases = [json.loads(line) for line in (ROOT / "tests/fixtures/voice_commands.jsonl").read_text().splitlines()]
    orders = tuple(DayOrder(**o) for o in json.loads((ROOT / "tests/fixtures/voice_orders.json").read_text()))
    intent = VoiceIntent(IntentStatus("voice"))
    model = ModelRuntime(ModelSettings("ollama", MODEL, 60))
    if MODE == "native":
        model = StrictAnswers(model)
    rows, latencies, kinds = [], [], Counter()
    for case in cases:
        start = time.monotonic()
        got = run(intent, model, case, orders)
        latencies.append(time.monotonic() - start)
        want = case["expect"]
        if got == want:
            kinds["correct"] += 1
            kinds["done as expected"] += want["outcome"] == "done"
            continue
        # a wrong action changed an order differently from what was meant; anything else is a harmless failure
        kind = "wrong action" if got["outcome"] == "done" else (
            "missed" if want["outcome"] == "done" else "other error code")
        kinds[kind] += 1
        rows.append(f"| {case['transcript']} | {json.dumps(want, ensure_ascii=False)} | "
                    f"{json.dumps(got, ensure_ascii=False)} | {kind} |")
    valid = sum(c["expect"]["outcome"] == "done" for c in cases)
    done = kinds["done as expected"]
    latencies.sort()
    p95 = latencies[int(len(latencies) * 0.95)]
    report = [
        f"# Voice command accuracy ({MODEL}, {MODE} answers)", "",
        f"- Cases: {len(cases)} ({valid} should change an order)",
        f"- Fully correct: {kinds['correct']} ({kinds['correct'] / len(cases):.0%})",
        f"- **Wrong actions: {kinds['wrong action']}**",
        f"- Valid commands done correctly: {done}/{valid} ({done / valid:.0%})",
        f"- Different error code only: {kinds['other error code']}",
        f"- Latency: median {latencies[len(latencies) // 2]:.1f}s, p95 {p95:.1f}s", "",
        "| Transcript | Expected | Got | Kind |", "|---|---|---|---|", *rows, "",
    ]
    (ROOT / "reports/voice-accuracy-v3.md").write_text("\n".join(report))
    assert kinds["wrong action"] == 0, "\n".join(rows)
    assert done / valid >= 0.95, "\n".join(rows)

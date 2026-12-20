"""Run the fixture set through the `zalo` intent with the configured model and write an accuracy report (T4).

    uv run python scripts/extractor_accuracy.py [--provider ollama|cloudflare] [--out FILE]
                                                [--label "after T4a"] [--mode prompted|native]

The provider is `--provider`, else LLM_PROVIDER, else ollama. Ollama needs to be running with OLLAMA_MODEL (default
qwen2.5:7b-instruct); cloudflare needs CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN (and CLOUDFLARE_MODEL). The
fixture text is sent to the chosen provider. The fixtures are synthetic messages written
for this project, not real chat data. The report contains the fixture text, which is not customer data.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from assistant.contracts.model import (
    ModelInvalid,
    ModelRequest,
    ModelResponse,
    ModelTimeout,
    ModelUnavailable,
)
from assistant.contracts.outcome import Outcome
from assistant.events import FailureKind, Message, Order
from assistant.order_assistant import RetryableFailure
from assistant.order_assistant.preorder import PreorderConfig, PreorderIntent
from assistant.order_assistant.preorder.case import PreorderCase
from assistant.order_assistant.reading import read_line
from assistant.order_assistant.status import IntentStatus
from assistant.ports import AnswerModel
from assistant.shared.model_adapter import create_model_runtime
from assistant.shared.model_adapter.settings import PROVIDERS

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "messages.jsonl"


class StrictAnswers:
    """The same model, asked to hold each answer to the request's schema ("native"). Only to compare: the Assistant
    asks for "prompted" answers, chosen by measurement (order-intake 2.design.md "Model runtime")."""

    def __init__(self, model: AnswerModel) -> None:
        self.model = model

    def ask(self, request: ModelRequest, *, timeout: float | None = None) -> ModelResponse:
        assert request.output_format is not None
        strict = replace(request, output_format=replace(request.output_format, strict=True))
        return self.model.ask(strict, timeout=timeout)


def load_cases(path: Path = FIXTURES) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_case(intent: PreorderIntent, model: AnswerModel, case: dict) -> dict:
    m = Message(
        f"fixture/{case['id']}", "fixture", "Khách", False, case["text"], datetime.fromisoformat(case["created"])
    )
    t0 = time.monotonic()
    zalo_case = PreorderCase.of(m)  # as PreorderIntent.open() builds it
    e: Order | Outcome | RetryableFailure
    try:
        e = read_line(intent, zalo_case, model)
    except (ModelUnavailable, ModelTimeout, ModelInvalid) as error:
        e = intent.model_failed(zalo_case, error)
    exp = case["expect"]
    row = {
        "id": case["id"],
        "text": case["text"],
        "created": case["created"][:10],
        "expect": exp,
        "seconds": round(time.monotonic() - t0, 2),
    }
    if isinstance(e, RetryableFailure) or (not isinstance(e, Order) and e.status == "failed"):
        kind = e.kind if isinstance(e, RetryableFailure) else FailureKind.PERMANENT
        got = f"FAILED {kind}: {e.reason.removeprefix('extractor: ')}"
        row.update(got=got, ok_class=False, ok_op=False, ok_qty=False, ok_date=False)
    elif isinstance(e, Order) and not e.unclear:  # an unclear note (spec preorder 2.6) is scored as not an order
        o = e
        row.update(
            got=f"{o.op.value} qty={o.qty} date={o.date}",
            ok_class=exp["order"],
            ok_op=exp["order"] and o.op.value == exp.get("op", "add"),
            ok_qty=exp["order"] and o.qty == exp["qty"],
            ok_date=exp["order"] and (exp["date"] is None or o.date == exp["date"]),
        )
    else:
        row.update(
            got=f"not an order ({e.unclear if isinstance(e, Order) else e.reason})",
            ok_class=not exp["order"],
            ok_op=not exp["order"],
            ok_qty=not exp["order"],
            ok_date=not exp["order"],
        )
    row["ok"] = row["ok_class"] and row["ok_op"] and row["ok_qty"] and row["ok_date"]
    return row


def evaluate(config: PreorderConfig | None = None, mode: str = "prompted") -> list[dict]:
    config = config or PreorderConfig.from_env()
    intent = PreorderIntent(IntentStatus("fixtures"), max_days_ahead=config.max_days_ahead)
    model: AnswerModel = create_model_runtime(config.model_settings)
    if mode == "native":
        model = StrictAnswers(model)
    return [run_case(intent, model, c) for c in load_cases()]


def summary(rows: list[dict]) -> dict:
    orders = [r for r in rows if r["expect"]["order"]]
    adds = [r for r in orders if r["expect"].get("op", "add") == "add"]
    changes = [r for r in orders if r["expect"].get("op", "add") != "add"]
    non = [r for r in rows if not r["expect"]["order"]]

    def pct(xs: list[bool]) -> str:
        return f"{sum(xs)}/{len(xs)} ({100 * sum(xs) / max(len(xs), 1):.0f}%)"

    return {
        "all correct": pct([r["ok"] for r in rows]),
        "order vs not-an-order": pct([r["ok_class"] for r in rows]),
        "orders detected (recall)": pct([r["ok_class"] for r in orders]),
        "non-orders ignored": pct([r["ok_class"] for r in non]),
        "op correct on new orders (add)": pct([r["ok_op"] for r in adds]),
        "op correct on changes (reduce/set/cancel)": pct([r["ok_op"] for r in changes]),
        "add fully correct": pct([r["ok"] for r in adds]),
        "qty correct on orders": pct([r["ok_qty"] for r in orders]),
        "date correct on orders": pct([r["ok_date"] for r in orders]),
    }


def report(rows: list[dict], model: str, label: str, provider: str = "ollama") -> str:
    s = summary(rows)
    secs = sorted(r["seconds"] for r in rows)
    lines = [
        f"# Extractor accuracy: {label}",
        "",
        f"Provider `{provider}`, model `{model}`, {len(rows)} synthetic fixture messages "
        "([tests/fixtures/messages.jsonl](../tests/fixtures/messages.jsonl)), run on "
        + datetime.now().strftime("%Y-%m-%d %H:%M")
        + ".",
        f"Median time per message {secs[len(secs) // 2]:.1f} s, slowest {secs[-1]:.1f} s.",
        "",
        "| Measure | Result |",
        "|---|---|",
        *[f"| {k} | {v} |" for k, v in s.items()],
        "",
        "## Misses",
        "",
        "| # | Created | Message | Expected | Got |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        if not r["ok"]:
            exp = r["expect"]
            want = (
                f"{exp.get('op', 'add')} qty={exp['qty']} date={exp['date'] or 'any'}"
                if exp["order"]
                else f"no order ({exp['why']})"
            )
            text = r["text"].replace("|", "\\|")
            lines.append(f"| {r['id']} | {r['created']} | {text} | {want} | {r['got']} |")
    if all(r["ok"] for r in rows):
        lines.append("| | | none | | |")
    return "\n".join(lines) + "\n"


def default_out(provider: str) -> str:
    """The local baseline keeps its committed name; a hosted run gets its own file so it never overwrites it."""
    name = "extractor-accuracy.md" if provider == "ollama" else f"extractor-accuracy-{provider}.md"
    return str(ROOT / "reports" / name)


def main() -> None:
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="report file; default reports/extractor-accuracy[-<provider>].md")
    ap.add_argument("--label", default="first run")
    ap.add_argument("--provider", choices=PROVIDERS, help="model provider; default LLM_PROVIDER, else ollama")
    ap.add_argument(
        "--mode",
        choices=("prompted", "native"),
        default="prompted",
        help="how the answer is asked for; only to compare (ADR-0019 step 3)",
    )
    args = ap.parse_args()
    env = dict(os.environ)
    if args.provider:
        env["LLM_PROVIDER"] = args.provider
    cfg = PreorderConfig.from_env(env)
    out = args.out or default_out(cfg.provider)
    rows = evaluate(cfg, args.mode)
    Path(out).write_text(report(rows, cfg.model, args.label, cfg.provider), encoding="utf-8")
    for k, v in summary(rows).items():
        print(f"{k}: {v}")
    print(f"report: {out}")


if __name__ == "__main__":
    main()

"""`uv run chaos`: run the scenarios against the local pipeline and say which ones broke it."""

from __future__ import annotations

import argparse

from chaos_zalo_reader.local import ASSISTANT_KEY, URL, LocalPipeline, NotReady
from chaos_zalo_reader.run import run
from chaos_zalo_reader.scenarios import SCENARIOS, Scenario

NOTHING = Scenario("normal order", "nothing: it shows that the pipeline works", lambda _: iter(()))

START_ASSISTANT = f"""The normal order did not get through, so there is nothing to break yet. Is an Assistant running
on the local queue? In apps/assistant-v2:

  OTEL_SDK_DISABLED=true SUPABASE_URL={URL} SUPABASE_API_KEY={ASSISTANT_KEY} uv run assistant"""


def main() -> None:
    known = {s.name: s for s in SCENARIOS}
    parser = argparse.ArgumentParser(prog="chaos", description="Try to break the local order pipeline.")
    parser.add_argument("names", nargs="*", metavar="scenario", help="run only these; the default is all of them")
    parser.add_argument("--list", action="store_true", help="show the scenarios and stop")
    parser.add_argument(
        "--wait", type=float, default=150, metavar="SECONDS", help="how long the queue may take to empty (150)"
    )
    args = parser.parse_args()
    if args.list:
        for s in SCENARIOS:
            print(f"{s.name:16} {s.tries}")
        return
    if unknown := [n for n in args.names if n not in known]:
        parser.error(f"unknown scenario: {', '.join(unknown)}. See --list")

    pipeline = LocalPipeline()
    try:
        pipeline.prepare()
    except NotReady as e:
        raise SystemExit(str(e)) from None
    if _show(NOTHING, pipeline, args.wait):
        raise SystemExit(START_ASSISTANT)
    broken = [s.name for s in ([known[n] for n in args.names] or SCENARIOS) if _show(s, pipeline, args.wait)]
    if broken:
        raise SystemExit(f"\n{len(broken)} broke the pipeline: {', '.join(broken)}")
    print("\nThe pipeline survived.")


def _show(scenario: Scenario, pipeline: LocalPipeline, limit: float) -> bool:
    """Run it and print one line. True when it broke the pipeline."""
    print(f"{scenario.name:16} ", end="", flush=True)
    result = run(scenario, pipeline, limit)
    answers = ", ".join(f"{n}x HTTP {status}" for status, n in sorted(result.statuses.items()))
    print(f"{result.broken or 'ok'}  ({result.seconds:.0f} s{', ' + answers if answers else ''})", flush=True)
    return result.broken is not None

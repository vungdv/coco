"""`uv run chaos`: send each scenario to the event queue and say which ones broke the pipeline."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from urllib.parse import urlsplit

import requests

from chaos_zalo_reader.queue import QueueClient
from chaos_zalo_reader.run import NotClean, Runner
from chaos_zalo_reader.scenarios import MARK, SCENARIOS, Scenario

NOT_CLEAN = f"""
Messages of the chaos may still block the queue. Run `uv run chaos --clean` until it says that the queue is empty.
If that does not help, run this in the Supabase SQL editor:
  delete from event_queue where queue = 'inbox.zalo' and id like '%{MARK}%';"""


def main() -> None:
    known = {s.name: s for s in SCENARIOS}
    parser = argparse.ArgumentParser(prog="chaos", description="Try to break the order pipeline, without an order.")
    parser.add_argument("names", nargs="*", metavar="scenario", help="send only these; the default is all of them")
    parser.add_argument("--list", action="store_true", help="show the scenarios and stop")
    parser.add_argument("--clean", action="store_true", help="only remove what an earlier run left in the queue")
    parser.add_argument("--wait", type=float, default=60, metavar="SECONDS", help="without progress, it is stuck (60)")
    parser.add_argument("--yes", action="store_true", help="do not ask before sending")
    args = parser.parse_args()
    if args.list:
        for s in SCENARIOS:
            print(f"{s.name:16} {s.tries}")
        return
    if unknown := [n for n in args.names if n not in known]:
        parser.error(f"unknown scenario: {', '.join(unknown)}. See --list")
    _send([known[n] for n in args.names] or SCENARIOS, args)


def _send(chosen: Sequence[Scenario], args: argparse.Namespace) -> None:
    if missing := [k for k in ("SUPABASE_URL", "SUPABASE_API_KEY") if not os.environ.get(k)]:
        raise SystemExit(f"set {' and '.join(missing)}")

    url = os.environ["SUPABASE_URL"]
    runner = Runner(QueueClient(url, os.environ["SUPABASE_API_KEY"]), args.wait)
    try:
        if args.clean:
            print(f"Removed {runner.clean()}. The queue is empty.")
            return
        if not args.yes:
            _confirm(len(chosen), urlsplit(url).netloc)
        broken = _run_all(runner, chosen)
    except KeyboardInterrupt:
        raise SystemExit("Stopped. If you stopped the clean-up too, run `uv run chaos --clean`.") from None
    except NotClean:
        raise SystemExit(NOT_CLEAN) from None
    except requests.RequestException as e:
        raise SystemExit(f"\nThe queue cannot be used: {type(e).__name__}.{NOT_CLEAN}") from None
    if broken:
        raise SystemExit(f"\n{len(broken)} broke the pipeline: {', '.join(broken)}")
    print("\nThe pipeline survived.")


def _confirm(count: int, host: str) -> None:
    print(f"This sends {count} scenarios to {host}. None can become an order.")
    print("While one blocks the queue, real orders wait: often up to 4 minutes, at worst 10.")
    if input("Go on? [y/N] ").strip().lower() != "y":
        raise SystemExit("Nothing was sent.")


def _run_all(runner: Runner, scenarios: Sequence[Scenario]) -> list[str]:
    """The names of those that broke the pipeline. Whatever ends the run, its messages are removed first."""
    if not runner.passes():
        runner.clean()
        raise SystemExit("A harmless message does not get through. Is the Assistant running on this queue?")
    broken = []
    try:
        for s in scenarios:
            print(f"{s.name:16} ", end="", flush=True)
            result = runner.run(s)
            answers = ", ".join(f"{n}x HTTP {status}" for status, n in sorted(result.statuses.items()))
            print(f"{result.broken or 'ok'}  ({result.seconds:.0f} s, {answers})", flush=True)
            if result.broken:
                broken.append(s.name)
                if not runner.passes():  # the Assistant waits up to a minute after failures, so give it a second try
                    if not runner.passes():
                        raise SystemExit("\nThe pipeline did not recover, so the run stops here.")
    except BaseException:
        print("\nRemoving its messages from the queue ...", flush=True)
        runner.clean()
        raise
    return broken

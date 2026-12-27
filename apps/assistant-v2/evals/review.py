"""`uv run python -m evals.review [--since DAY]`: the orders staff changed after the assistant wrote them, for the
weekly review (docs/architecture/agent-evals.md, "Layer 3: learn").

It holds customers' names and words. So it prints to a terminal only, saves nothing, and sends nothing to the
observability stack."""

import argparse
import datetime as dt
import os
import sys
from getpass import getpass

from assistant.vietnamese import VN_TZ
from evals.corrections import corrected, render
from evals.staff_orders import StaffError, StaffOrders

DAYS = 7


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m evals.review", description="List the orders staff corrected.")
    parser.add_argument(
        "--since", type=dt.date.fromisoformat, metavar="YYYY-MM-DD", help=f"first day (default: {DAYS} days ago)"
    )
    day = parser.parse_args().since or dt.datetime.now(VN_TZ).date() - dt.timedelta(days=DAYS)
    if not sys.stdout.isatty():
        sys.exit("The list holds customers' messages, so it is shown in a terminal only, never in a file or a log.")
    missing = [k for k in ("SUPABASE_URL", "SUPABASE_ANON_KEY") if not os.environ.get(k)]
    if missing:
        sys.exit(f"set {' and '.join(missing)}")

    since = dt.datetime.combine(day, dt.time(), VN_TZ)
    try:
        with StaffOrders(os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"]) as orders:
            orders.sign_in(input("Email: "), getpass("Password: "))
            found = corrected(orders.changed_since(since), since)
    except StaffError as error:
        sys.exit(str(error))
    print(f"\nCorrected since {day.isoformat()}: {len(found)}\n")
    if found:
        print(render(found))
        print("\nWas the assistant wrong? Add a case for each mistake, in invented words: the case files are public.")


if __name__ == "__main__":
    main()

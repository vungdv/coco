"""Live check (spec v3 T6): send a voice command as a staff user and wait for the Assistant's answer on the
chef's reply queue (ADR-0026).

Needs SUPABASE_URL, SUPABASE_ANON_KEY, STAFF_EMAIL, STAFF_PASSWORD, and the Assistant running.
Usage: uv run python scripts/check_voice.py "Kiểm Tra, 2 suất" [YYYY-MM-DD]
It changes real orders: use a test name, then "Kiểm Tra xoá đơn" to remove it.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime

import requests

from assistant.events import VN_TZ


def main() -> int:
    url, anon = os.environ["SUPABASE_URL"].rstrip("/"), os.environ["SUPABASE_ANON_KEY"]
    transcript = sys.argv[1]
    day = sys.argv[2] if len(sys.argv) > 2 else datetime.now(VN_TZ).date().isoformat()
    login = requests.post(f"{url}/auth/v1/token?grant_type=password", headers={"apikey": anon}, timeout=30,
                          json={"email": os.environ["STAFF_EMAIL"], "password": os.environ["STAFF_PASSWORD"]})
    login.raise_for_status()
    headers = {"apikey": anon, "authorization": f"Bearer {login.json()['access_token']}"}
    sent = requests.post(f"{url}/rest/v1/rpc/send_voice_command", timeout=30, headers=headers,
                         json={"p_transcript": transcript, "p_delivery_date": day})
    sent.raise_for_status()
    command_id, started = sent.json()["id"], time.monotonic()
    while time.monotonic() - started < 60:
        rows = requests.get(
            f"{url}/rest/v1/event_queue?select=data&queue=like.replies.voice.*&subject=eq.{command_id}",
            headers=headers, timeout=30).json()
        if rows:
            data, took = rows[0]["data"], time.monotonic() - started
            print(f"{data['status']} in {took:.1f}s", json.dumps(data.get("result"), ensure_ascii=False))
            return 0 if data["status"] == "done" else 1
        time.sleep(0.5)
    print("not picked up within 60s: is the Assistant running?")
    return 2


if __name__ == "__main__":
    sys.exit(main())

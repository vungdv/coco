"""The reader's login QR calls against the real Zalo Login API and table (`pytest -m supabase`; the function is served
with `supabase functions serve`)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from zalo_reader.events import VN_TZ, LoginQr
from zalo_reader.ports import LoginQrUnavailable
from zalo_reader.qr_store import SupabaseLoginQrStore

pytestmark = pytest.mark.supabase

NOW = datetime(2030, 1, 1, 9, 0, tzinfo=VN_TZ)


def qr(image: str) -> LoginQr:
    return LoginQr("data:image/png;base64," + image, NOW, NOW + timedelta(seconds=90))


def test_given_a_code_when_put_replaced_and_cleared_then_the_table_holds_one_row_and_then_none(local_supabase):
    """10.1, 10.2, 10.3, 10.4. Risk: the request shape drifts from the API, and the board would show nothing."""
    store = SupabaseLoginQrStore(local_supabase.url, local_supabase.api_key)
    store.put(qr("AAAA"))
    store.put(qr("BBBB"))
    rows = local_supabase.login_qr_rows()
    assert [r["image"] for r in rows] == ["data:image/png;base64,BBBB"]
    store.clear()
    store.clear()  # again: fine when there is none
    assert local_supabase.login_qr_rows() == []


def test_given_a_wrong_key_then_the_put_is_unavailable_and_nothing_is_stored(local_supabase):
    store = SupabaseLoginQrStore(local_supabase.url, "wrong-key")
    with pytest.raises(LoginQrUnavailable):
        store.put(qr("AAAA"))
    assert local_supabase.login_qr_rows() == []

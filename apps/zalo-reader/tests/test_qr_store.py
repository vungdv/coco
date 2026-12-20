"""SupabaseLoginQrStore: the request it sends to the Zalo Login API and how it maps the answers (10.1, 10.11)."""

from __future__ import annotations

from datetime import datetime

import pytest
import requests

from zalo_reader.events import VN_TZ, LoginQr
from zalo_reader.ports import LoginQrUnavailable
from zalo_reader.qr_store import SupabaseLoginQrStore

IMAGE = "data:image/png;base64,SECRETIMAGE"
QR = LoginQr(IMAGE, datetime(2026, 12, 20, 9, 0, tzinfo=VN_TZ), datetime(2026, 12, 20, 9, 1, 30, tzinfo=VN_TZ))


class FakeSession:
    def __init__(self, status: int = 204, error: Exception | None = None) -> None:
        self.status, self.error, self.calls = status, error, []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if self.error:
            raise self.error
        r = requests.Response()
        r.status_code = self.status
        return r

    def close(self) -> None:
        pass


def store(session) -> SupabaseLoginQrStore:
    return SupabaseLoginQrStore("https://p.supabase.co/", "key-123", timeout=7, session=session)


def test_given_a_code_when_put_then_it_is_sent_with_the_key_and_the_timeout():
    s = FakeSession()
    store(s).put(QR)
    method, url, kw = s.calls[0]
    assert (method, url) == ("PUT", "https://p.supabase.co/functions/v1/zalo-login/qr")
    assert kw["headers"] == {"x-api-key": "key-123"} and kw["timeout"] == 7
    assert kw["json"] == {
        "image": IMAGE,
        "captured_at": "2026-12-20T09:00:00+07:00",
        "expires_at": "2026-12-20T09:01:30+07:00",
    }


def test_when_cleared_then_a_delete_is_sent():
    s = FakeSession()
    store(s).clear()
    assert s.calls[0][0] == "DELETE" and "json" not in s.calls[0][2]


@pytest.mark.parametrize("status", [400, 401, 413, 422, 429, 500, 503])
def test_given_any_answer_but_204_then_the_store_is_unavailable_and_the_error_has_no_image(status):
    """Risk: a refused or failed call is taken for stored, or its error carries the credential."""
    with pytest.raises(LoginQrUnavailable) as e:
        store(FakeSession(status)).put(QR)
    assert str(status) in str(e.value) and "SECRET" not in str(e.value)


def test_given_the_network_fails_then_the_store_is_unavailable_and_the_error_has_no_image():
    with pytest.raises(LoginQrUnavailable) as e:
        store(FakeSession(error=requests.ConnectionError(f"cannot reach, body {IMAGE}"))).put(QR)
    assert "SECRET" not in str(e.value)

"""LoginWatcher: the login QR code is kept while Zalo shows its login page, then removed (preorder 10.1 to 10.12)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from zalo_reader.browser import BrowserError
from zalo_reader.events import VN_TZ, LoginQr
from zalo_reader.login import LoginWatcher
from zalo_reader.ports import LoginQrUnavailable

PNG_A = "data:image/png;base64,AAAA" + "A" * 100
PNG_B = "data:image/png;base64,BBBB" + "B" * 100


class FakeStore:
    def __init__(self) -> None:
        self.puts: list[LoginQr] = []
        self.clears = 0
        self.fail_puts = 0
        self.fail_clears = 0

    def put(self, qr: LoginQr) -> None:
        if self.fail_puts:
            self.fail_puts -= 1
            raise LoginQrUnavailable("down")
        self.puts.append(qr)

    def clear(self) -> None:
        if self.fail_clears:
            self.fail_clears -= 1
            raise LoginQrUnavailable("down")
        self.clears += 1


class FakePage:
    """A driver whose login page shows what the test sets, and records the clicks."""

    def __init__(self) -> None:
        self.page: object = {"qr": PNG_A, "expired": False}
        self.clicked: list[str] = []

    def eval_json(self, js: str) -> object:
        if isinstance(self.page, Exception):
            raise self.page
        return self.page

    def click(self, selector: str) -> None:
        self.clicked.append(selector)


class Clock:
    def __init__(self) -> None:
        self.t = datetime(2026, 12, 20, 9, 0, tzinfo=VN_TZ)

    def __call__(self) -> datetime:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)


def make(refresh_selector: str = "") -> tuple[LoginWatcher, FakePage, FakeStore, Clock]:
    page, store, clock = FakePage(), FakeStore(), Clock()
    watcher = LoginWatcher(
        page,  # type: ignore[arg-type]
        store,
        "script",
        refresh_selector=refresh_selector,
        ttl_seconds=90,
        refresh_seconds=60,
        now=clock,
    )
    return watcher, page, store, clock


def test_given_the_login_page_when_polled_then_the_code_is_stored_with_its_expiry():
    """10.1, 10.6. Risk: staff never get a code, or one with no end."""
    w, _, store, clock = make()
    w.on_login_page()
    assert [(q.image, q.captured_at, q.expires_at) for q in store.puts] == [
        (PNG_A, clock.t, clock.t + timedelta(seconds=90))
    ]


def test_given_an_unchanged_code_when_polled_again_then_it_is_stored_again_only_when_due():
    """10.2. Risk: a put every 2 s, or a copy that runs out while the code is still good."""
    w, _, store, clock = make()
    w.on_login_page()
    clock.advance(2)
    w.on_login_page()
    assert len(store.puts) == 1
    clock.advance(58)
    w.on_login_page()
    assert len(store.puts) == 2


def test_given_a_new_code_when_polled_then_it_replaces_the_stored_one_at_once():
    """10.2. Risk: staff scan a code Zalo already dropped."""
    w, page, store, clock = make()
    w.on_login_page()
    page.page = {"qr": PNG_B, "expired": False}
    clock.advance(2)
    w.on_login_page()
    assert [q.image for q in store.puts] == [PNG_A, PNG_B]


def test_given_a_failed_put_when_polled_again_then_the_code_is_sent_again_and_nothing_raises():
    """10.7. Risk: a store outage stops the reader, or the code is never sent after a failure."""
    w, _, store, clock = make()
    store.fail_puts = 1
    w.on_login_page()
    assert store.puts == []
    clock.advance(2)
    w.on_login_page()
    assert len(store.puts) == 1


def test_given_the_page_shows_the_code_expired_then_zalos_control_is_clicked_and_nothing_is_stored():
    """10.8. Risk: the chef is shown a dead code for ever."""
    w, page, store, _ = make(refresh_selector=".qr-refresh")
    page.page = {"qr": PNG_A, "expired": True}
    w.on_login_page()
    assert (page.clicked, store.puts) == ([".qr-refresh"], [])


def test_given_no_refresh_control_is_known_then_an_expired_code_clicks_nothing():
    w, page, store, _ = make()
    page.page = {"qr": PNG_A, "expired": True}
    w.on_login_page()
    assert (page.clicked, store.puts) == ([], [])


def test_given_no_code_on_the_page_then_it_is_logged_and_nothing_is_stored(caplog):
    """10.7: the state stays login required; the missing code is a sign Zalo changed its page."""
    w, page, store, _ = make()
    page.page = {"qr": None, "expired": False}
    with caplog.at_level(logging.WARNING):
        w.on_login_page()
    assert store.puts == [] and "login_qr_missing" in caplog.text


def test_given_the_browser_fails_or_answers_oddly_then_the_poll_goes_on(caplog):
    w, page, store, _ = make()
    page.page = BrowserError("down")
    w.on_login_page()
    page.page = "not an object"
    w.on_login_page()
    assert store.puts == []


def test_given_the_login_works_then_the_code_is_removed_once():
    """10.4, 10.12. Risk: a scanned code stays on the board."""
    w, _, store, _ = make()
    w.on_login_page()
    w.on_no_login_needed()
    w.on_no_login_needed()
    assert store.clears == 1


def test_given_a_start_with_no_login_needed_then_a_code_left_by_a_crash_is_removed_once():
    """10.12. Risk: a crashed run's code stays on the board."""
    w, _, store, _ = make()
    w.on_no_login_needed()
    w.on_no_login_needed()
    assert store.clears == 1


def test_given_a_failed_clear_then_it_is_tried_again_at_the_next_poll():
    w, _, store, _ = make()
    store.fail_clears = 1
    w.on_no_login_needed()
    w.on_no_login_needed()
    assert store.clears == 1


def test_given_a_stop_then_the_code_is_removed_and_a_failure_does_not_raise():
    """10.5."""
    w, _, store, _ = make()
    w.on_login_page()
    w.close()
    assert store.clears == 1
    w2, _, store2, _ = make()
    store2.fail_clears = 1
    w2.close()  # does not raise


def test_given_a_code_then_no_log_line_holds_the_image(caplog):
    """10.11. Risk: the code, a login credential, reaches the log."""
    w, _, store, _ = make()
    store.fail_puts = 1
    with caplog.at_level(logging.DEBUG):
        w.on_login_page()
        w.on_login_page()
        w.close()
    assert "AAAA" not in caplog.text

"""LoginWatcher: while Zalo Web shows its login page, keeps the login QR code in the store so that staff can scan it;
when the login works, or the reader stops, removes it (preorder 10.1 to 10.12, ADR-0036).

The store holds one latest value, so a call that fails is dropped and the next poll tries again: there is no retry
loop, which would keep sending an old code. The image is never logged.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from pydantic import ValidationError

from zalo_reader.browser import BrowserError, Driver
from zalo_reader.events import VN_TZ, LoginQr
from zalo_reader.ports import LoginQrStore, LoginQrUnavailable
from zalo_reader.reader import LoginQrPage

log = logging.getLogger(__name__)


class LoginWatcher:
    def __init__(
        self,
        driver: Driver,
        store: LoginQrStore,
        script: str,
        *,
        refresh_selector: str = "",
        ttl_seconds: float = 90.0,
        refresh_seconds: float = 60.0,
        now: Callable[[], datetime] = lambda: datetime.now(VN_TZ),
    ) -> None:
        self._driver, self._store, self._script = driver, store, script
        self._refresh_selector = refresh_selector
        self._ttl, self._refresh = timedelta(seconds=ttl_seconds), timedelta(seconds=refresh_seconds)
        self._now = now
        self._last_image: str | None = None
        self._last_put: datetime | None = None
        self._unsure = True  # a code from an earlier run may be stored: clear once when no login is needed (10.12)

    def on_login_page(self) -> None:
        """One poll that found the login page: store the code now shown, if it is new or due again (10.1, 10.2)."""
        page = self._read()
        if page is None:
            return
        if page.expired:  # Zalo's own control asks for a new code (10.8); the next poll stores it
            self._ask_for_new_code()
            return
        if page.qr is None:
            log.warning("login_qr_missing reason=%s", "unreadable" if page.error else "not_on_page")
            return
        now = self._now()
        due = self._last_put is None or now - self._last_put >= self._refresh
        if page.qr == self._last_image and not due:
            return
        try:
            self._store.put(LoginQr(page.qr, now, now + self._ttl))
        except LoginQrUnavailable as e:
            log.warning("login_qr_put_failed reason=%s", e)  # dropped: the next poll sends the code then shown
            return
        self._last_image, self._last_put, self._unsure = page.qr, now, True
        log.info("login_qr_put expires_at=%s", (now + self._ttl).isoformat())

    def on_no_login_needed(self) -> None:
        """One poll that did not find the login page: remove a code that may be stored, once (10.4, 10.12)."""
        if self._unsure:
            self._clear("login_qr_cleared")

    def close(self) -> None:
        """The reader stops: remove the code (10.5). A failure is logged; the code then expires on its own (10.6)."""
        if self._unsure:
            self._clear("login_qr_cleared_on_stop")

    def _clear(self, event: str) -> None:
        try:
            self._store.clear()
        except LoginQrUnavailable as e:
            log.warning("login_qr_clear_failed reason=%s", e)
            return
        self._unsure, self._last_image, self._last_put = False, None, None
        log.info(event)

    def _read(self) -> LoginQrPage | None:
        try:
            return LoginQrPage.model_validate(self._driver.eval_json(self._script))
        except BrowserError as e:
            log.warning("login_qr_read_failed reason=%s", e)
        except ValidationError:
            log.warning("login_qr_read_failed reason=unexpected_shape")
        return None

    def _ask_for_new_code(self) -> None:
        log.info("login_qr_expired_on_page")
        if not self._refresh_selector:
            return
        try:
            self._driver.click(self._refresh_selector)
        except BrowserError as e:
            log.warning("login_qr_refresh_failed reason=%s", e)

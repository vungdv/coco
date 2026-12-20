"""The login QR capture script in a real headless browser against a fixture login page (run with `-m browser`).

Uses its own playwright-cli session, never the operator's Zalo session. The selectors of the fixture are the guesses in
`selectors.json`; the real page is checked by hand (preorder task 22).
"""

from __future__ import annotations

import base64
import functools
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from zalo_reader.browser import BrowserDriver
from zalo_reader.config import ReaderConfig
from zalo_reader.reader import LoginQrPage, build_login_qr_script, load_selectors

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PNG_PREFIX = "data:image/png;base64,"

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def driver(tmp_path_factory):
    if shutil.which("playwright-cli") is None:
        pytest.skip("playwright-cli not installed")
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(FIXTURES))
    handler.log_message = lambda *a: None  # type: ignore[method-assign]
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cfg = ReaderConfig(pw_session="zoa-login-test", pw_profile_dir=tmp_path_factory.mktemp("profile"))
    d = BrowserDriver(cfg)
    d._call(["-s=zoa-login-test", "open", f"http://127.0.0.1:{server.server_port}/zalo_login.html"], 60)
    yield d
    d._call(["-s=zoa-login-test", "close"], 30)
    server.shutdown()


def capture(driver, **overrides) -> LoginQrPage:
    selectors = load_selectors() | {"login_qr": "#qr", "login_qr_expired": ".qr-expired"} | overrides
    return LoginQrPage.model_validate(driver.eval_json(build_login_qr_script(selectors)))


@pytest.mark.parametrize("mode", ["canvas", "image-data", "image-file", "svg", "wrapped"])
def test_given_the_code_in_any_form_then_a_png_data_url_comes_back(driver, mode):
    """10.1, 10.9. Risk: the reader sees no code because Zalo draws it another way."""
    driver.eval_json(f"() => {{ setMode('{mode}'); return '1'; }}")
    page = capture(driver)
    assert page.qr is not None and page.qr.startswith(PNG_PREFIX)
    assert base64.b64decode(page.qr[len(PNG_PREFIX) :])[:8] == b"\x89PNG\r\n\x1a\n"
    assert page.expired is False


def test_given_no_code_on_the_page_then_none_comes_back(driver):
    driver.eval_json("() => { document.getElementById('holder').innerHTML = ''; return '1'; }")
    assert capture(driver).qr is None


def test_given_the_expired_notice_is_visible_then_expired_is_true(driver):
    """10.8."""
    driver.eval_json("() => { document.getElementById('expired').style.display = 'block'; return '1'; }")
    assert capture(driver).expired is True

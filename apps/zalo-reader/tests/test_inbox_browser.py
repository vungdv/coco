"""The conversation list scripts in a real headless browser against a fixture page (run with `-m browser`).

Uses its own playwright-cli session, never the operator's Zalo session.
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from zalo_reader.browser import BrowserDriver
from zalo_reader.config import ReaderConfig
from zalo_reader.inbox import ChatFilter, ChatSwitcher, ListPage, list_script
from zalo_reader.reader import load_selectors

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CHATS = [("g" if n % 2 else "") + str(1000 + n) for n in range(14)]  # more than the page renders at once
SESSION = f"zoa-inbox-test-{os.getpid()}"  # its own, so parts of this file can run at the same time

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    if shutil.which("playwright-cli") is None:
        pytest.skip("playwright-cli not installed")
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(FIXTURES))
    handler.log_message = lambda *a: None  # type: ignore[method-assign]
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    d = BrowserDriver(ReaderConfig(pw_session=SESSION, pw_profile_dir=tmp_path_factory.mktemp("profile")))
    url = f"http://127.0.0.1:{server.server_port}/zalo_chat_list.html"
    d._call([f"-s={SESSION}", "open", url], 60)
    yield d
    d._call([f"-s={SESSION}", "close"], 30)
    server.shutdown()


@pytest.fixture
def driver(session):
    session._call([f"-s={SESSION}", "reload"], 30)
    return session


def clicked(driver) -> list[str]:
    return driver.eval_json("() => JSON.stringify(document.getElementById('clicked').textContent)").split()


def test_given_a_virtualised_list_then_every_chat_is_clicked_once_and_the_reader_then_stops(driver):
    """Risk: the script scrolls an element that does not move the list, so only the first screen is read."""
    switcher = ChatSwitcher(driver, load_selectors(), settle_seconds=0)
    read = None
    while switcher.open_next(read):
        read = switcher._current
        assert len(clicked(driver)) <= len(CHATS)
    assert clicked(driver) == CHATS


@pytest.mark.parametrize("emoji", ["😍", '<img alt="😍">', '<span class="emoji"></span>'])
def test_given_two_groups_are_named_then_only_they_and_the_private_chats_are_clicked(driver, emoji):
    """Risk: Zalo Web draws the emoji of the title as a picture, so the group is never found."""
    title = f"Cơm Phương Bắc {emoji}0900000000"
    driver.eval_json(
        f"() => {{ chats[11].title = {json.dumps(title)}; chats[3].title = 'Order&nbsp;2'; render(); return '1'; }}"
    )
    chats = ChatFilter(["Cơm Phương Bắc 😍0900000000", "Order 2"])
    switcher = ChatSwitcher(driver, load_selectors(), chats=chats, settle_seconds=0)
    read = None
    while switcher.open_next(read):
        read = switcher._current
        assert len(clicked(driver)) <= len(CHATS)
    assert clicked(driver) == [c for c in CHATS if not c.startswith("g") or c in (CHATS[3], CHATS[11])]


def test_given_the_list_then_unread_marks_and_a_changed_last_message_are_seen_without_their_text(driver):
    def page():
        return ListPage.model_validate(driver.eval_json(list_script(load_selectors(), 0)))

    before = page()
    assert [c.id for c in before.items if c.unread] == [CHATS[3]]
    driver.eval_json("() => { chats[1].last = 'mai 2 phần'; render(); return '1'; }")
    after = page()
    assert [a.id for a, b in zip(after.items, before.items, strict=True) if a.preview != b.preview] == [CHATS[1]]
    assert "phần" not in after.model_dump_json()


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("banner", ["start"]), ("confirm", []), ("failed", ["close"]), ("running", [CHATS[0]]), ("none", [CHATS[0]])],
)
def test_given_what_zalo_shows_about_syncing_then_the_right_thing_is_clicked(driver, mode, expected):
    """Risk: the reader clicks "do not sync" on the message that waits for the phone."""
    driver.eval_json(f"() => {{ setSync('{mode}'); return '1'; }}")
    ChatSwitcher(driver, load_selectors(), settle_seconds=0).open_next(None)
    assert clicked(driver) == expected

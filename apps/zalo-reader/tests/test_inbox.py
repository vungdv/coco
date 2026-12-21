"""The private chats and the wanted groups are read, with or without an unread mark (preorder story 1)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from zalo_reader.adapter import ZaloWebAdapter
from zalo_reader.browser import BrowserError
from zalo_reader.events import ReaderStatus
from zalo_reader.inbox import POLLS_TO_LOAD, AllChatsPoller, ChatFilter, ChatSwitcher, Conversation, VisitLog
from zalo_reader.reader import load_selectors

SEL = load_selectors()
ROWS = 3  # how many conversations the fake list renders at one scroll position
ROW_PX = 100


class PageDriver:
    """A Zalo page with a virtualised conversation list; clicking a chat opens it and clears its unread mark."""

    def __init__(self, chats, open_id=None, empty=(), drift=()):
        self.order = list(chats)
        self.unread = {i for i, u in chats.items() if u} if isinstance(chats, dict) else set()
        self.preview = {i: "p0" for i in self.order}
        self.titles = {}
        self.open_id, self.empty, self.drift = open_id, set(empty), set(drift)
        self.clicks, self.sync_clicks = [], 0
        self.fail_click = False
        self.keep_marks = False
        self.sync = {}
        self.login = False
        self.target = None

    def receive(self, chat):
        """A new message: the chat moves to the top, shows a new preview and an unread mark."""
        self.order.remove(chat)
        self.order.insert(0, chat)
        self.preview[chat] += "+"
        self.unread.add(chat)

    def eval_json(self, js):
        if "setAttribute" in js and "const want" in js:
            self.target = next(i for i in self.order if f'"{i}"' in js)
            return {"ok": True}
        if "sync_offered" in js:
            top = int(js.split("const top = ")[1].split(";")[0]) // ROW_PX
            shown = self.order[top : top + ROWS]
            return {
                "items": [
                    {
                        "index": n,
                        "id": i,
                        "title": self.titles.get(i, "x"),
                        "is_group": i.startswith("g"),
                        "unread": i in self.unread,
                        "preview": self.preview[i],
                    }
                    for n, i in enumerate(shown)
                ],
                "height": ROWS * ROW_PX,
                "at_end": top + ROWS >= len(self.order),
                **self.sync,
            }
        if self.login:
            return {"state": "LOGIN"}
        if self.open_id is None or self.open_id in self.empty:
            return {"state": "NO_CHAT"}
        if self.open_id in self.drift:
            return {"state": "NO_CHAT", "rendered_bubbles": 2}
        return {
            "state": "READING",
            "conversation": {
                "key": self.open_id,
                "title": self.titles.get(self.open_id, "x"),
                "is_group": self.open_id.startswith("g"),
            },
            "messages": [
                {
                    "message_key": self.preview[self.open_id],
                    "sent_at_ms": 1795400000000,
                    "sender_uid": "u1",
                    "sender": "An",
                    "kind": "text",
                    "text": "2 phần",
                }
            ],
        }

    def click(self, selector):
        if self.fail_click:
            raise BrowserError("x")
        if "sync" in selector:
            self.sync_clicks += 1
            return
        self.clicks.append(self.target)
        self.open_id = self.target
        if not self.keep_marks:
            self.unread.discard(self.target)


def poller(page, *groups):
    adapter = ZaloWebAdapter(page, "js", backfill_time=timedelta(0))
    switcher = ChatSwitcher(page, SEL, chats=ChatFilter(groups), settle_seconds=0, sleep=lambda _: None)
    return AllChatsPoller(adapter, switcher)  # type: ignore[arg-type]


def poll(p, times):
    return [m.key for _ in range(times) for m in p.poll().messages]


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_given_a_start_then_every_chat_is_read_group_and_private_with_or_without_an_unread_mark():
    """Risk: a chat already read on the phone has no unread mark, so its order is never seen."""
    page = PageDriver({"g1": False, "777": True, "888": False})
    keys = poll(poller(page), 6)
    assert sorted(page.clicks) == ["777", "888", "g1"]
    assert {"g1/p0", "777/p0", "888/p0"} == set(keys)


def test_given_more_chats_than_the_list_renders_then_it_is_scrolled_until_every_chat_is_read():
    """Risk: the virtualised list holds only the rows near the screen, so older chats are never opened."""
    page = PageDriver([f"c{n:02}" for n in range(20)])
    poll(poller(page), 25)
    assert page.clicks == page.order  # each once, from the top down


def test_given_every_chat_was_read_then_the_open_chat_stays_open():
    """Risk: the reader keeps clicking through the account for nothing."""
    page = PageDriver(["g1", "777"])
    p = poller(page)
    poll(p, 5)
    page.clicks.clear()
    poll(p, 5)
    assert page.clicks == []


def test_given_every_chat_was_read_when_a_message_comes_in_then_its_chat_is_opened_again():
    page = PageDriver([f"c{n}" for n in range(8)])
    p = poller(page)
    poll(p, 12)
    page.clicks.clear()
    page.receive("c2")
    assert "c2/p0+" in poll(p, 2) and page.clicks == ["c2"]


def test_given_the_message_was_read_on_the_phone_then_its_chat_is_still_opened():
    """Risk: only the unread mark is looked at, and the phone cleared it."""
    page = PageDriver(["g1", "777", "888"])
    p = poller(page)
    poll(p, 6)
    page.receive("777")
    page.unread.clear()
    assert "777/p0+" in poll(p, 2)


def test_given_a_long_first_round_when_a_message_comes_in_then_it_does_not_wait_for_the_end():
    page = PageDriver([f"c{n:02}" for n in range(20)])
    p = poller(page)
    poll(p, 8)
    page.receive("c01")
    assert "c01/p0+" in poll(p, 2)


# --- one group and every private chat (1.15, 1.16) --------------------------------------------------------------------

GROUP = "Cơm Phương Bắc 😍0900000000"


def test_given_one_group_is_named_then_it_and_every_private_chat_are_read_and_no_other_group():
    page = PageDriver(["g1", "777", "g2", "888", "g3"])
    page.titles = {"g2": GROUP}
    keys = poll(poller(page, GROUP), 8)
    assert page.clicks == ["777", "g2", "888"]
    assert set(keys) == {"777/p0", "g2/p0", "888/p0"}


def test_given_a_whole_screen_of_other_groups_then_the_chats_below_it_are_still_read():
    """Risk: a screen with nothing to read looks like a list that is still loading, and the round stops there."""
    page = PageDriver([*(f"g{n}" for n in range(3 * ROWS)), "777"])
    assert "777/p0" in poll(poller(page, GROUP), 4) and page.clicks == ["777"]


def test_given_a_new_message_in_another_group_then_it_is_not_opened():
    page = PageDriver(["g1", "777"])
    p = poller(page, GROUP)
    poll(p, 4)
    page.receive("g1")
    assert "g1/p0+" not in poll(p, 4) and page.clicks == ["777"]


def test_given_somebody_opens_another_group_in_the_window_then_it_is_not_read_and_reading_goes_on():
    """Risk: the open chat is read whatever it is, so a private group's messages reach the queue."""
    page = PageDriver(["g1", "777"], open_id="g1")
    p = poller(page, GROUP)
    assert poll(p, 4) == ["777/p0"] * 3
    page.open_id = "g1"
    assert poll(p, 5) == []
    page.receive("777")
    assert set(poll(p, 2)) == {"777/p0+"}


def test_given_another_group_was_open_in_between_then_the_history_of_the_chat_is_read_again():
    """Risk: many messages come in meanwhile, and only those still on the screen are read."""
    page = PageDriver(["g1", "777"], open_id="777")
    p = poller(page, GROUP)
    scrolls = []
    p.adapter.scroll_script = lambda dy: scrolls.append(dy) or "scroll"
    p.adapter.sleep = lambda _: None
    poll(p, 2)
    assert scrolls  # read once, when it was opened
    page.open_id = "g1"
    poll(p, 1)
    scrolls.clear()
    page.open_id = "777"
    poll(p, 1)
    assert scrolls


@pytest.mark.parametrize(
    ("title", "wanted"),
    [
        (GROUP, True),
        ("Cơm Phương Bắc 0900000000", True),  # Zalo Web draws the emoji as a picture
        ("  com phuong bac 😍 0900000000 ", True),
        ("Cơm Phương Bắc", False),
        ("Cơm Phương Bắc 😍0900000000 - nội bộ", False),
        ("", False),
        (None, False),
    ],
)
def test_the_group_title_must_match_in_letters_and_digits(title, wanted):
    assert ChatFilter([GROUP]).wants(title, is_group=True) is wanted
    assert ChatFilter([GROUP]).wants(title, is_group=False)


@pytest.mark.parametrize(("titles", "warned"), [({"g1": GROUP}, False), ({}, True)])
def test_given_the_named_group_is_not_in_the_list_then_the_log_says_so_without_the_title(titles, warned, caplog):
    """Risk: a typing mistake in ZALO_CHAT silently loses every order of the group."""
    page = PageDriver(["g1", "777"])
    page.titles = titles
    poll(poller(page, GROUP), 5)
    assert ("group_not_found" in caplog.text) is warned and "0900000000" not in caplog.text


def test_given_two_groups_are_named_then_both_and_the_private_chats_are_read_and_no_other_group():
    page = PageDriver(["g1", "g2", "777", "g3", "888"])
    page.titles = {"g1": GROUP, "g2": "Gia đình", "g3": "Order\u00a02"}  # Zalo Web writes a no-break space
    keys = poll(poller(page, GROUP, "Order 2"), 8)
    assert page.clicks == ["g1", "777", "g3", "888"]
    assert set(keys) == {"g1/p0", "777/p0", "g3/p0", "888/p0"}


def test_given_one_of_two_named_groups_is_missing_then_the_log_says_which(caplog):
    """Risk: the group that is found hides the one with a typing mistake."""
    page = PageDriver(["g1", "777"])
    page.titles = {"g1": GROUP}
    poll(poller(page, GROUP, "Ordr 2"), 5)
    assert "group_not_found position=2" in caplog.text and "position=1" not in caplog.text
    assert "Ordr" not in caplog.text


def test_given_a_title_of_only_emoji_then_it_does_not_open_every_group():
    """Risk: nothing is left of the title to compare, which must not mean "every group"."""
    chats = ChatFilter(["😍"])
    assert not chats.wants("Gia đình", is_group=True) and not chats.wants("🎉", is_group=True)


# --- which chat is next -----------------------------------------------------------------------------------------------


def conv(id_, unread=False, preview=""):
    return Conversation(index=0, id=id_, unread=unread, preview=preview)


def test_given_the_same_text_twice_then_the_new_unread_mark_shows_it():
    """Risk: "1 phần" sent twice looks like no change in the list."""
    v = VisitLog()
    v.opened(conv("a", unread=True, preview="x"))
    assert v.next([conv("a", preview="x")], None) is None  # the mark was cleared by reading
    assert v.next([conv("a", unread=True, preview="x")], None) is not None


def test_given_unread_marks_that_stay_then_the_other_chats_still_get_their_turn():
    """Risk: two chats whose mark does not clear take turns for ever."""
    page = PageDriver({"a": True, "b": True, "c": False, "d": False})
    page.keep_marks = True
    poll(poller(page), 8)
    assert page.clicks == ["a", "b", "c", "d"]


# --- chats that cannot be read ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["empty", "drift"])
def test_given_a_chat_that_cannot_be_read_then_the_others_are_read_anyway(kind):
    """Risk (seen live 2026-12-21): the first chat was empty, was clicked on every poll, and nothing else was read."""
    page = PageDriver(["g1", "777", "888"], open_id="g1", **{kind: ["g1"]})
    keys = poll(poller(page), 2 * POLLS_TO_LOAD + 4)
    assert {"777/p0", "888/p0"} <= set(keys) and page.clicks.count("g1") == 1


def test_given_a_chat_that_loads_slowly_then_the_reader_waits_for_it():
    """Risk: the reader moves on before the messages show, and the chat then counts as read."""
    page = PageDriver(["g1", "777"], empty=["g1"])
    p = poller(page)
    poll(p, POLLS_TO_LOAD)
    page.empty.clear()
    assert "g1/p0" in poll(p, 1)


def test_given_the_history_was_not_read_to_the_end_then_the_chat_stays_open():
    """Risk: the page hiccups while scrolling, the reader moves on, and the older messages are never read."""

    class Hiccup(PageDriver):
        reads = 0

        def eval_json(self, js):
            if js == "js":
                self.reads += 1
                if self.reads == 2:  # the read after the first scroll
                    return {"state": "NO_CHAT"}
            return super().eval_json(js)

    page = Hiccup(["g1", "777"], open_id="g1")
    adapter = ZaloWebAdapter(
        page,  # type: ignore[arg-type]
        "js",
        scroll_script=lambda dy: "scroll",
        backfill_time=timedelta(0),
        settle_seconds=0,
        sleep=lambda _: None,
    )
    p = AllChatsPoller(adapter, ChatSwitcher(page, SEL, settle_seconds=0, sleep=lambda _: None))
    assert p.poll().messages == [] and page.clicks == []
    assert [m.key for m in p.poll().messages] == ["g1/p0"] and page.clicks == ["777"]


# --- first login and sync ---------------------------------------------------------------------------------------------


def test_given_zalo_offers_to_sync_then_it_is_accepted_once_and_every_chat_is_read_again_after_it():
    """Risk: after the first login the chats are empty until the sync, and they are never looked at again."""
    page = PageDriver(["g1", "777"], empty=["g1", "777"])
    page.sync = {"sync_offered": True}
    p = poller(page)
    poll(p, 1)
    assert page.sync_clicks == 1 and page.clicks == []
    page.sync = {"sync_popup": True}  # "confirm on your phone" covers the list
    poll(p, 5)
    assert page.sync_clicks == 1 and page.clicks == []
    page.sync = {"sync_running": True}
    poll(p, 8)  # opens the chats, still empty
    page.sync, page.empty = {}, set()
    assert {"g1/p0", "777/p0"} <= set(poll(p, 6))


def test_given_the_sync_offer_stays_then_it_is_not_clicked_again_and_the_chats_are_read():
    page = PageDriver(["g1", "777"])
    page.sync = {"sync_offered": True}
    assert {"g1/p0", "777/p0"} <= set(poll(poller(page), 6)) and page.sync_clicks == 1


def test_given_nobody_confirms_the_sync_then_its_message_is_closed_and_the_chats_are_read():
    page = PageDriver(["g1", "777"])
    page.sync = {"sync_popup": True, "sync_failed": True}
    p = poller(page)
    poll(p, 1)
    assert page.sync_clicks == 1 and page.clicks == []
    page.sync = {}
    assert {"g1/p0", "777/p0"} <= set(poll(p, 6))


def test_given_zalo_logs_out_when_logged_in_again_then_the_sync_is_accepted_and_every_chat_is_read_again():
    page = PageDriver(["g1", "777"])
    page.sync = {"sync_offered": True}
    p = poller(page)
    poll(p, 6)
    page.clicks.clear()
    page.login = True
    assert p.poll().state is ReaderStatus.LOGIN_REQUIRED and page.clicks == []
    page.login, page.open_id = False, None
    poll(p, 6)
    assert page.sync_clicks == 2 and sorted(page.clicks) == ["777", "g1"]


# --- errors -----------------------------------------------------------------------------------------------------------


def test_given_the_list_is_still_loading_then_the_round_starts_when_it_shows():
    page = PageDriver([])
    p = poller(page)
    poll(p, 2)
    chats = [f"c{n}" for n in range(8)]
    page.order, page.preview = list(chats), {c: "p0" for c in chats}
    poll(p, 12)
    assert page.clicks == chats


def test_given_the_click_fails_then_the_state_is_browser_failed():
    page = PageDriver(["g1", "777"], open_id="g1")
    page.fail_click = True
    assert poller(page).poll().state is ReaderStatus.BROWSER_FAILED

"""Every chat of the account is read, group or private; the unread ones are visited in turn."""

from __future__ import annotations

from datetime import timedelta

from zalo_reader.adapter import ZaloWebAdapter
from zalo_reader.browser import BrowserError
from zalo_reader.events import ReaderStatus
from zalo_reader.inbox import AllChatsPoller, ChatSwitcher, Conversation, next_to_open
from zalo_reader.reader import load_selectors

SEL = load_selectors()


def conv(i, id_, unread=False):
    return Conversation(index=i, id=id_, unread=unread)


def test_given_unread_chats_when_one_is_open_then_the_next_unread_other_chat_is_chosen():
    items = [conv(0, "g1", True), conv(1, "777"), conv(2, "888", True)]
    assert next_to_open(items, "g1").id == "888"  # the open chat is not "next" even if it still shows a mark
    assert next_to_open(items, "555").id == "g1"
    assert next_to_open([conv(0, "g1"), conv(1, "777")], "g1") is None


def test_given_no_chat_open_then_the_first_chat_is_chosen():
    assert next_to_open([conv(0, "777"), conv(1, "g1", True)], None).id == "777"
    assert next_to_open([], None) is None


class PageDriver:
    """A Zalo page with a conversation list; clicking a chat opens it."""

    def __init__(self, chats, open_id=None, *, unread_tab=True, filtered=False):
        self.chats, self.open_id, self.clicks, self.fail_click = chats, open_id, [], False  # chats: {id: unread}
        self.target, self.unread_tab, self.filtered = None, unread_tab, filtered

    def eval_json(self, js):
        if "setAttribute" in js:
            self.target = next(i for i in self.chats if f'"{i}"' in js)
            return {"ok": True}
        if "unread:" in js:
            return {
                "ready": True,
                "filtered": self.filtered,
                "unread_tab": self.unread_tab,
                "items": [{"index": n, "id": i, "unread": u} for n, (i, u) in enumerate(self.chats.items())],
            }
        if self.open_id is None:
            return {"state": "NO_CHAT"}
        return {
            "state": "READING",
            "conversation": {"key": self.open_id, "title": "x", "is_group": self.open_id.startswith("g")},
            "messages": [
                {
                    "message_key": "1_u1",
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
        if selector == SEL["conv_tab_unread"]:
            self.unread_tab = True
            self.clicks.append("unread_tab")
            return
        if selector == SEL["conv_label_filter_close"]:
            self.filtered = False
            self.clicks.append("filter_close")
            return
        self.clicks.append(self.target)
        self.open_id = self.target
        self.chats[self.target] = False


def poller(page):
    adapter = ZaloWebAdapter(page, "js", backfill_time=timedelta(0))
    return AllChatsPoller(adapter, ChatSwitcher(page, SEL, settle_seconds=0, sleep=lambda _: None))  # type: ignore[arg-type]


def test_given_a_private_chat_is_open_then_its_messages_are_read():
    """Risk: a customer's private message is dropped because the chat is not a group."""
    res = poller(PageDriver({"777": False}, open_id="777")).poll()
    assert res.state is ReaderStatus.READY and [m.key for m in res.messages] == ["777/1_u1"]


def test_given_other_chats_are_unread_then_each_is_opened_and_read_in_turn():
    page = PageDriver({"g1": False, "777": True, "888": True}, open_id="g1")
    p = poller(page)
    keys = [m.key for _ in range(3) for m in p.poll().messages]
    assert page.clicks == ["777", "888"] and keys == ["g1/1_u1", "777/1_u1", "888/1_u1"]


def test_given_nothing_is_unread_then_the_open_chat_stays_open():
    page = PageDriver({"g1": False, "777": False}, open_id="g1")
    poller(page).poll()
    assert page.clicks == []


def test_given_no_chat_is_open_then_the_first_chat_is_opened_and_nothing_is_read_yet():
    page = PageDriver({"777": False, "g1": False})
    res = poller(page).poll()
    assert res.state is ReaderStatus.NO_CHAT_OPEN and page.clicks == ["777"]


def test_given_the_click_fails_then_the_state_is_browser_failed():
    page = PageDriver({"g1": False, "777": True}, open_id="g1")
    page.fail_click = True
    assert poller(page).poll().state is ReaderStatus.BROWSER_FAILED


def test_given_the_login_page_then_no_chat_is_clicked():
    class Login(PageDriver):
        def eval_json(self, js):
            return {"state": "LOGIN"} if "readState" in js or js == "js" else super().eval_json(js)

    page = Login({"777": True}, open_id=None)
    assert poller(page).poll().state is ReaderStatus.LOGIN_REQUIRED and page.clicks == []


def test_given_the_list_shows_all_chats_then_the_unread_tab_is_selected_before_a_chat_is_chosen():
    """Risk: the list is virtualized, so an unread chat below the busy groups in view is never seen."""
    page = PageDriver({"g1": False, "777": True}, open_id="g1", unread_tab=False)
    p = poller(page)
    p.poll()
    assert page.clicks == ["unread_tab"]
    p.poll()
    assert page.clicks == ["unread_tab", "777"]


def test_given_the_strangers_box_is_unread_then_it_is_opened_and_its_chats_are_read_then_the_filter_is_removed():
    """Risk: clicking Zalo's "Tin nhắn từ người lạ" leaves the list filtered to strangers, and the reader never sees the
    groups again (live check 2026-12-21)."""
    page = PageDriver({"g1": False, "stranger_box": True}, open_id="g1")
    p = poller(page)
    p.poll()
    assert page.clicks == ["stranger_box"]
    page.filtered, page.chats = True, {"555": True}  # Zalo shows the strangers' chats
    p.poll()
    page.chats = {"555": False}
    p.poll()
    assert page.clicks == ["stranger_box", "555", "filter_close"] and not page.filtered


def test_given_no_chat_is_open_and_nothing_is_unread_then_the_reader_is_ready():
    """Risk: with nothing to read the state stays NO_CHAT_OPEN and the order board warns for nothing."""
    page = PageDriver({})
    res = poller(page).poll()
    assert res.state is ReaderStatus.READY and page.clicks == []

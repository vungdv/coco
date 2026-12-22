"""Ported from zalo-adater tests/test_all.py (adapter, reader, store parts) and adapted to the push design."""

from __future__ import annotations

from datetime import timedelta

import pytest

from zalo_reader.adapter import ZaloWebAdapter
from zalo_reader.browser import BrowserError
from zalo_reader.config import ReaderConfig
from zalo_reader.events import ReaderStatus
from zalo_reader.reader import build_reader_script, load_selectors


class FakeDriver:
    def __init__(self, value=None, error=None):
        self.value, self.error = value, error

    def ensure_open(self):
        if self.error:
            raise self.error

    def eval_json(self, js):
        if self.error:
            raise self.error
        return self.value

    def relaunch(self):
        return True


def page(messages, **kw):
    return {
        "state": "READING",
        "conversation": {"key": "g1", "title": "Shop", "is_group": True},
        "messages": messages,
        **kw,
    }


BASE = 1_795_400_000_000  # 2026-11-23: small test times are offsets from here (a 1970 time counts as unknown)


def raw(key, ts, text="hi", kind="text", **kw):
    return {
        "message_key": key,
        "sent_at_ms": BASE + ts,
        "sender_uid": "u1",
        "sender": "An",
        "kind": kind,
        "text": text,
        **kw,
    }


def make(value=None, error=None):
    return ZaloWebAdapter(FakeDriver(value, error), "js", backfill_time=timedelta(0))


def test_poll_returns_text_oldest_first_and_leaves_out_images_and_empty_bubbles():
    a = make(
        page([raw("2_u1", 2000), raw("1_u1", 1000), raw("3_u1", 3000, kind="image"), raw("4_u1", 4000, text=None)])
    )
    res = a.poll()
    assert res.state is ReaderStatus.READY
    assert [m.key for m in res.messages] == ["g1/1_u1", "g1/2_u1"]
    assert res.messages[0].sent_at.utcoffset().total_seconds() == 7 * 3600
    assert (res.messages[0].chat, res.messages[0].sender, res.messages[0].is_self) == ("Shop", "An", False)
    assert res.messages[0].is_group
    assert [m.key for m in a.poll().messages] == ["g1/1_u1", "g1/2_u1"]  # a re-read emits them again (order-intake 1.2)


def test_given_a_bubble_whose_time_no_date_can_hold_when_polled_then_it_is_logged_and_the_others_are_read(caplog):
    """Risk: one misread bubble stops the reader, or reaches the queue as a message."""
    a = make(page([raw("1_u1", 1000), raw("2_u1", 0, sent_at_ms=10**18), raw("3_u1", 3000)]))
    res = a.poll()
    assert res.state is ReaderStatus.READY
    assert [m.key for m in res.messages] == ["g1/1_u1", "g1/3_u1"]
    assert "message_unreadable key=g1/2_u1 reason=time_out_of_range" in caplog.text


def test_given_a_private_chat_when_polled_then_its_messages_say_private_with_the_contact_name():
    """Risk: a private message reaches the queue marked as a group's, or with the chat key as its name."""
    private = page([raw("1_u1", 1000)], conversation={"key": "u1", "title": "An", "is_group": False})
    [m] = make(private).poll().messages
    assert (m.is_group, m.chat) == (False, "An")


def test_given_a_title_spaced_with_no_break_spaces_when_polled_then_the_chat_name_has_plain_spaces():
    """Risk: "CHỢ\u00a0FPT\u00a02", as Zalo Web shows it, never equals the group's name "CHỢ FPT 2"."""
    spaced = page([raw("1_u1", 1000)], conversation={"key": "g1", "title": " CHỢ\u00a0FPT\u00a0 2 ", "is_group": True})
    [m] = make(spaced).poll().messages
    assert m.chat == "CHỢ FPT 2"


def test_given_a_chat_with_no_title_when_polled_then_its_messages_have_no_chat_name():
    """Risk: the conversation key is published as if it were the group's name."""
    untitled = page([raw("1_u1", 1000)], conversation={"key": "g1", "title": None, "is_group": True})
    [m] = make(untitled).poll().messages
    assert (m.is_group, m.chat) == (True, "")


class ScrollDriver:
    """A virtualized list: each scroll up mounts older messages; the reader sees one window at a time."""

    def __init__(self, windows, conv="g1"):
        self.windows, self.conv, self.i, self.scrolls = windows, conv, 0, []

    def ensure_open(self):
        pass

    def eval_json(self, js):
        if js.startswith("scroll:"):
            self.scrolls.append(js)
            if js != "scroll:bottom":
                self.i = min(self.i + 1, len(self.windows) - 1)
            return {"ok": True}
        i = self.i
        return page(
            self.windows[i],
            conversation={"key": self.conv, "title": "Shop", "is_group": True},
            scroll_top=0 if i == len(self.windows) - 1 else 500,
            client_height=1000,
        )

    def relaunch(self):
        return True


def make_backfill(windows, conv="g1", **kw):
    driver = ScrollDriver(windows, conv)
    a = ZaloWebAdapter(
        driver,
        "js",
        scroll_script=lambda dy: "scroll:bottom" if dy is None else f"scroll:{dy}",
        settle_seconds=0,
        sleep=lambda _: None,
        **kw,
    )
    return a, driver


def test_conversation_change_reads_whole_history_then_only_visible():
    windows = [
        [raw("5_u1", 5000), raw("6_u1", 6000)],
        [raw("3_u1", 3000), raw("4_u1", 4000)],
        [raw("1_u1", 1000), raw("2_u1", 2000)],
    ]
    a, d = make_backfill(windows, backfill_time=timedelta(0))
    res = a.poll()
    assert [m.key for m in res.messages] == [f"g1/{n}_u1" for n in range(1, 7)]
    assert d.scrolls[-1] == "scroll:bottom"  # left at the newest message
    d.i = 0
    d.scrolls.clear()
    assert [m.key for m in a.poll().messages] == ["g1/5_u1", "g1/6_u1"] and d.scrolls == []  # no more scrolling


def test_backfill_runs_once_per_chat_open():
    """Push design (changed from the spike): the event queue holds what was emitted, so the history is not
    scrolled again on every poll. The visible messages are still returned, and the queue drops those it knows."""
    windows = [[raw("2_u1", 2000)], [raw("1_u1", 1000)]]
    a, d = make_backfill(windows, backfill_time=timedelta(0))
    assert [m.key for m in a.poll().messages] == ["g1/1_u1", "g1/2_u1"]
    d.i = 0
    d.scrolls.clear()
    assert [m.key for m in a.poll().messages] == ["g1/2_u1"] and d.scrolls == []


def test_opening_another_chat_backfills_it():
    windows = [[raw("2_u1", 2000)], [raw("1_u1", 1000)]]
    a, d = make_backfill(windows, backfill_time=timedelta(0))
    a.poll()
    d.conv, d.i = "g2", 0
    d.scrolls.clear()
    assert [m.key for m in a.poll().messages] == ["g2/1_u1", "g2/2_u1"] and d.scrolls


def test_backfill_stops_at_the_hour_window():
    """Risk: the window is read as days, so an hour of history becomes 24 times too much, or none."""
    hour = 3600 * 1000
    now = 100 * hour
    windows = [
        [raw("a", now - 1000)],
        [raw("b", now - hour // 2)],
        [raw("c", now - 2 * hour)],
        [raw("d", now - 3 * hour)],
    ]
    a, d = make_backfill(windows, backfill_time=timedelta(hours=1), clock=lambda: (BASE + now) / 1000)
    assert [m.key for m in a.poll().messages] == ["g1/b", "g1/a"]  # c is older than 1 hour: dropped; d never loaded
    assert d.i == 2


def test_private_chat_sender_falls_back_to_title():
    v = page([raw("1_u1", 1000, sender=None)])
    v["conversation"]["is_group"] = False
    a = make(v)
    assert a.poll().messages[0].sender == "Shop"


def test_group_sender_with_only_a_uid_is_empty_FR4():
    a = make(page([raw("1_u9", 1000, sender=None, sender_uid="u9")]))
    assert a.poll().messages[0].sender == ""


def test_sender_name_from_another_bubble_of_the_same_uid():
    a = make(page([raw("1_u1", 1000, sender=None)], senders={"u1": "Mai"}))
    assert a.poll().messages[0].sender == "Mai"


def test_sender_id_is_the_zalo_uid():
    a = make(page([raw("1_u1", 1000, sender_uid="123456789")]))
    assert a.poll().messages[0].sender_id == "123456789"


@pytest.mark.parametrize("uid,is_self", [("unknown", False), ("0", True), ("123", True)])
def test_sender_id_is_empty_without_a_trusted_uid(uid, is_self):
    a = make(page([raw("1_x", 1000, sender_uid=uid, is_self=is_self)]))
    assert a.poll().messages[0].sender_id == ""


def test_own_message_is_marked_is_self():
    a = make(page([raw("1_0", 1000, sender=None, sender_uid="0", is_self=True)]))
    m = a.poll().messages[0]
    assert m.is_self and m.sender == ""


@pytest.mark.parametrize(
    "value,state",
    [
        ({"state": "LOGIN"}, ReaderStatus.LOGIN_REQUIRED),
        ({"state": "NO_CHAT"}, ReaderStatus.NO_CHAT_OPEN),
        ({"state": "NO_CHAT", "rendered_bubbles": 5}, ReaderStatus.SELECTOR_DRIFT),
        ({"state": "ERROR", "error": "x"}, ReaderStatus.SELECTOR_DRIFT),
        (page([], rendered_bubbles=4), ReaderStatus.SELECTOR_DRIFT),
        (page([], drift="x"), ReaderStatus.SELECTOR_DRIFT),
        ({"nonsense": 1}, ReaderStatus.SELECTOR_DRIFT),
    ],
)
def test_states(value, state):
    a = make(value)
    assert a.poll().state is state


def test_browser_failure():
    a = make(error=BrowserError("x"))
    assert a.poll().state is ReaderStatus.BROWSER_FAILED


def test_reader_script_builds_from_packaged_selectors():
    script = build_reader_script(load_selectors())
    assert "readState" in script and "#messageViewContainer" in script


@pytest.mark.parametrize(
    ("value", "span"),
    [
        ("01:00", timedelta(hours=1)),
        ("00:45", timedelta(minutes=45)),
        ("36:30", timedelta(hours=36, minutes=30)),
        ("00:00", timedelta(0)),
        ("", timedelta(hours=1)),
    ],
)
def test_given_backfill_time_as_hh_mm_then_it_is_that_time_span(value, span):
    """Risk: `01:00` is read as a number of days or seconds."""
    assert ReaderConfig.from_env({"BACKFILL_TIME": value}).backfill_time == span


@pytest.mark.parametrize("value", ["1", "1h", "01:60", "-1:00", "1:2:3", "01:00:00"])
def test_given_backfill_time_that_is_not_hh_mm_then_the_start_is_refused_naming_it(value):
    """Risk: a typo silently becomes the default window, or the whole history."""
    with pytest.raises(ValueError, match="BACKFILL_TIME"):
        ReaderConfig.from_env({"BACKFILL_TIME": value})


def test_config_from_env():
    c = ReaderConfig.from_env({"BACKFILL_TIME": "02:30", "POLL_INTERVAL_SECONDS": ""})
    assert (c.backfill_time, c.poll_interval_seconds, c.selectors_path) == (
        timedelta(hours=2, minutes=30),
        2.0,
        None,
    )


def test_given_a_synced_chat_when_polled_then_visible_messages_older_than_the_window_are_dropped():
    """Risk: only the first read honours BACKFILL_TIME; later polls return the old bubbles on screen."""
    minute = 60 * 1000
    now = 100 * minute
    windows = [[raw("old", now - 20 * minute), raw("new", now - minute)]]
    a, d = make_backfill(windows, backfill_time=timedelta(minutes=5), clock=lambda: (BASE + now) / 1000)
    a.poll()  # opens the chat and reads its history
    d.i = 0
    assert [m.key for m in a.poll().messages] == ["g1/new"]


def test_given_messages_arrive_during_the_history_read_when_polled_again_then_the_gap_is_read_up_to_the_last_one_read():
    """Risk: a busy group sends more than a screen of messages while its history is scrolled; the ones in between are
    never mounted again and are never read."""
    minute = 60 * 1000
    now = 100 * minute
    windows = [[raw("c", now - 2 * minute)], [raw("b", now - 3 * minute)], [raw("a", now - 4 * minute)]]
    a, d = make_backfill(windows, backfill_time=timedelta(minutes=10), clock=lambda: (BASE + now) / 1000)
    assert [m.key for m in a.poll().messages] == ["g1/a", "g1/b", "g1/c"]
    # 30 messages came in while scrolling: the bottom screen holds only the newest two; "c" is out of sight
    d.windows = [[raw("z", now - 1000), raw("y", now - 2000)], [raw("m", now - minute)], [raw("c", now - 2 * minute)]]
    d.i, d.scrolls = 0, []
    assert [m.key for m in a.poll().messages] == ["g1/c", "g1/m", "g1/y", "g1/z"]
    assert d.scrolls and d.scrolls[-1] == "scroll:bottom"


def test_given_a_chat_read_before_when_it_is_opened_again_then_only_what_came_after_is_scrolled():
    """Risk: every return to a busy group scrolls its whole window again (minutes), so the other chats wait."""
    minute = 60 * 1000
    now = 100 * minute
    windows = [[raw("b", now - minute)], [raw("a", now - 5 * minute)]]
    a, d = make_backfill(windows, backfill_time=timedelta(minutes=30), clock=lambda: (BASE + now) / 1000)
    a.poll()
    d.windows = [
        [raw("e", now - 10 * 1000), raw("d", now - 20 * 1000)],  # on screen when g1 is opened again
        [raw("c", now - 40 * 1000)],
        [raw("b", now - minute)],  # the newest message read before
        [raw("a", now - 5 * minute)],  # older than the overlap: not scrolled to
        [raw("0", now - 20 * minute)],
    ]
    d.i, d.scrolls = 0, []
    assert [m.key for m in a.poll().messages] == ["g1/a", "g1/b", "g1/c", "g1/d", "g1/e"]
    assert d.i == 3

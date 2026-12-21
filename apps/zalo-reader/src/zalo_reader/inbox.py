"""Read the conversations of the restaurant's Zalo account, read or unread: every private chat, and of the groups only
those named in `ZALO_CHAT`, or every group when it is empty (preorder story 1).

Any message in those chats is a reason to look at it as a preorder. So after a start every one of them in the list
is opened once, from the top down; the list is virtualised, so it is scrolled on the way. After that a chat is opened
again when its last message in the list changes or it gets an unread mark. The unread mark alone is not enough: it is
gone when somebody has read the chat on the phone first. The top of the list is looked at before every step, so a new
message does not wait for the first round to end.

A chat with nothing readable (empty, or not synced to this browser) must not hold up the others: after a few polls the
reader moves on. After the first login Zalo offers to sync the messages from the phone; the reader accepts once, the
phone confirms, and when the sync ends every chat is opened again.

JS only lists the conversations and tags what to click; the choice is made here and the click is real browser input
(playwright-cli). Chat titles and previews are never logged, and a preview leaves the page only as a hash. A group that
is not wanted is never clicked; if somebody opens it in the window, it is not read.
"""

from __future__ import annotations

import json
import logging
import time
import unicodedata
from collections.abc import Callable, Sequence
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from zalo_reader.adapter import PollResult, ZaloWebAdapter
from zalo_reader.browser import BrowserError
from zalo_reader.events import ReaderStatus

log = logging.getLogger(__name__)

TARGET_ATTR = "data-zoa-target"
SYNC_ATTR = "data-zoa-sync"
POLLS_TO_LOAD = 3  # polls a clicked chat gets to show its messages before the reader moves on


def normalize_title(title: str) -> str:
    """Letters and digits only, without case or accents: Zalo Web may draw an emoji as a picture, which has no text."""
    decomposed = unicodedata.normalize("NFKD", title.casefold().replace("đ", "d"))
    return "".join(c for c in decomposed if unicodedata.category(c)[0] in "LN")


class ChatFilter:
    """Which chats are read: every private chat, and only the groups with these titles (none given = every group)."""

    def __init__(self, group_titles: Sequence[str] = ()) -> None:
        self.groups = [normalize_title(t) for t in group_titles]

    def wants(self, title: str | None, *, is_group: bool) -> bool:
        return not is_group or not self.groups or self.position(title) is not None

    def position(self, title: str | None) -> int | None:
        """Which of the named groups has this title, counted from 1."""
        key = normalize_title(title or "")
        return self.groups.index(key) + 1 if key and key in self.groups else None


class Conversation(BaseModel):
    model_config = ConfigDict(extra="ignore")
    index: int
    id: str = ""
    title: str = Field(default="", repr=False)  # never logged
    is_group: bool = False
    unread: bool = False
    preview: str = ""  # hash of the last message shown in the list


class ListPage(BaseModel):
    """The conversations rendered at one scroll position, and what Zalo shows about syncing messages."""

    model_config = ConfigDict(extra="ignore")
    items: list[Conversation] = Field(default_factory=list)
    height: float = 0
    at_end: bool = True
    sync_offered: bool = False
    sync_popup: bool = False  # covers the chat list, so no chat can be clicked
    sync_running: bool = False
    sync_failed: bool = False


class InputDriver(Protocol):
    def eval_json(self, js: str) -> object: ...
    def click(self, selector: str) -> None: ...


def list_script(selectors: dict[str, str], top: int) -> str:
    """Scroll the conversation list to `top` pixels and return a `ListPage`. Tags the sync button to click, if any."""
    return (
        "async () => {\n"
        f"const SEL = {json.dumps(selectors, ensure_ascii=False)};\n"
        f"const top = {int(top)};\n"
        f"for (const a of ['{TARGET_ATTR}', '{SYNC_ATTR}'])\n"
        "  document.querySelectorAll('[' + a + ']').forEach(e => e.removeAttribute(a));\n"
        "const sc = document.querySelector(SEL.chat_list_scroller);\n"
        "if (sc && Math.abs(sc.scrollTop - top) > 1) {\n"
        "  sc.scrollTop = top;\n"
        "  await new Promise(r => setTimeout(r, 300));\n"  # the virtualised list renders the new rows
        "}\n"
        "const hash = (s) => { let h = 0x811c9dc5;\n"
        "  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 0x01000193) >>> 0;\n"
        "  return h.toString(16); };\n"
        "const items = Array.from(document.querySelectorAll(SEL.chat_list_item)).map((e, i) => ({index: i,\n"
        "  id: e.getAttribute(SEL.conv_item_id_attr) || '',\n"
        "  title: (e.querySelector(SEL.conv_item_title) || {}).textContent || '',\n"
        "  is_group: (e.getAttribute(SEL.conv_item_id_attr) || '').startsWith('g')\n"
        "    || !!e.querySelector(SEL.conv_item_group_marker),\n"
        "  unread: !!e.querySelector(SEL.conv_item_unread),\n"
        "  preview: hash((e.querySelector(SEL.conv_item_preview) || {}).textContent || '')}));\n"
        "const popup = document.querySelector(SEL.sync_popup);\n"
        "const offer = document.querySelector(popup ? SEL.sync_popup_start : SEL.sync_banner_start);\n"
        "const failed = popup && popup.querySelector(SEL.sync_popup_error);\n"
        "const button = failed ? document.querySelector(SEL.sync_popup_close) : offer;\n"
        f"if (button) button.setAttribute('{SYNC_ATTR}', '1');\n"
        "return JSON.stringify({items: items, height: sc ? sc.clientHeight : 0,\n"
        "  at_end: !sc || sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 5,\n"
        "  sync_offered: !!offer && !failed, sync_popup: !!popup, sync_failed: !!(failed && button),\n"
        "  sync_running: !!document.querySelector(SEL.sync_banner_running)});\n"
        "}"
    )


def mark_script(selectors: dict[str, str], index: int, conv_id: str) -> str:
    """Tag the chosen conversation for a real click, if it is still the same item (the list may have re-rendered)."""
    return (
        "() => {\n"
        f"const SEL = {json.dumps(selectors, ensure_ascii=False)};\n"
        f"const e = Array.from(document.querySelectorAll(SEL.chat_list_item))[{int(index)}];\n"
        f"const want = {json.dumps(conv_id)};\n"
        "if (!e || e.getAttribute(SEL.conv_item_id_attr) !== want) return JSON.stringify({ok: false});\n"
        f"e.setAttribute('{TARGET_ATTR}', '1');\n"
        "return JSON.stringify({ok: true});\n"
        "}"
    )


class VisitLog:
    """Which chats were opened in this run, and what the list showed for each at that moment."""

    def __init__(self) -> None:
        self._seen: dict[str, Conversation] = {}  # least recently opened first

    def clear(self) -> None:
        self._seen.clear()

    def opened(self, c: Conversation) -> None:
        # What the list showed before the chat was read: a message that comes in during the read looks like a change,
        # so the chat is read once more instead of being missed.
        self._seen.pop(c.id, None)
        self._seen[c.id] = c

    def next(self, items: list[Conversation], open_key: str | None) -> Conversation | None:
        """A chat never opened, else the least recently opened one with something new; None when all are read."""
        for c in items:
            old = self._seen.get(c.id)
            if old is not None and old.unread and not c.unread:  # the mark was cleared: the next one is news
                self._seen[c.id] = old.model_copy(update={"unread": False})
        rank = {key: n for n, key in enumerate(self._seen)}
        wanted = [c for c in items if c.id and c.id != open_key and self._is_news(c)]
        return min(wanted, key=lambda c: rank.get(c.id, -1), default=None)

    def _is_news(self, c: Conversation) -> bool:
        old = self._seen.get(c.id)
        return old is None or c.preview != old.preview or (c.unread and not old.unread)


class ChatSwitcher:
    def __init__(
        self,
        driver: InputDriver,
        selectors: dict[str, str],
        *,
        chats: ChatFilter | None = None,
        settle_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.driver = driver
        self.sel = selectors
        self.chats = chats or ChatFilter()
        self.settle_seconds = settle_seconds
        self.sleep = sleep
        self._visits = VisitLog()
        self.reset()

    def reset(self) -> None:
        """Forget everything: Zalo Web is logged out, and after the next login it may need a sync again."""
        self._start_round()
        self._current: str | None = None  # the chat clicked last
        self._loading = 0  # polls left for it to show its messages
        self._sync_asked = False
        self._syncing = False

    def _start_round(self) -> None:
        self._visits.clear()
        self._round_top: int | None = 0  # how far down the list the round got; None = every chat was opened
        self._groups_seen: set[int | None] = set()  # positions of the named groups found in the list

    def open_next(self, read_key: str | None) -> bool:
        """Click the next conversation to read. `read_key` is the chat just read, None when none was readable.

        True when one was clicked; the next read shows which chat is open.
        """
        if read_key is not None and read_key == self._current:
            self._loading = 0
        if self._loading > 0:
            self._loading -= 1
            if self._loading > 0:
                return False
            log.warning("chat_not_readable key=%s", self._current)
        page = self._list(0)
        if page is None or self._handle_sync(page):
            return False
        open_key = read_key or self._current
        chosen = self._next(page, open_key) or self._continue_round(open_key)
        if chosen is None:
            return False
        return self._open(chosen)

    def _next(self, page: ListPage, open_key: str | None) -> Conversation | None:
        wanted = [c for c in page.items if self.chats.wants(c.title, is_group=c.is_group)]
        self._groups_seen.update(self.chats.position(c.title) for c in wanted if c.is_group)
        return self._visits.next(wanted, open_key)

    def _continue_round(self, open_key: str | None) -> Conversation | None:
        while self._round_top is not None:
            page = self._list(self._round_top)
            if page is None or not page.items:  # the list is still loading
                return None
            chosen = self._next(page, open_key)
            if chosen is not None:
                return chosen
            if page.at_end:
                self._round_top = None
                log.info("chat_round_done")
                for n in range(1, len(self.chats.groups) + 1):
                    if n not in self._groups_seen:
                        log.warning(
                            "group_not_found position=%d: no group in the chat list has this ZALO_CHAT title", n
                        )
            else:
                self._round_top += max(int(page.height * 0.8), 100)
        return None

    def _open(self, chosen: Conversation) -> bool:
        marked = self.driver.eval_json(mark_script(self.sel, chosen.index, chosen.id))
        if not (isinstance(marked, dict) and marked.get("ok")):
            log.info("chat_switch result=list_changed")
            return False
        self.driver.click(f'[{TARGET_ATTR}="1"]')
        log.info("chat_switch key=%s unread=%s", chosen.id, chosen.unread)
        self._visits.opened(chosen)
        self._current, self._loading = chosen.id, POLLS_TO_LOAD
        self.sleep(self.settle_seconds)
        return True

    def _list(self, top: int) -> ListPage | None:
        try:
            return ListPage.model_validate(self.driver.eval_json(list_script(self.sel, top)))
        except ValidationError as exc:
            log.warning("chat_list_unreadable errors=%d", exc.error_count())
            return None

    def _handle_sync(self, page: ListPage) -> bool:
        """Accept Zalo's offer to sync, once per run. True while no chat can be opened because of it."""
        if page.sync_failed:  # nobody confirmed on the phone: close the message, so the chats can be opened
            log.warning("sync_failed")
            self.driver.click(f'[{SYNC_ATTR}="1"]')
            return True
        if page.sync_offered and not self._sync_asked:
            self._sync_asked = self._syncing = True
            log.warning("sync_requested: confirm it in Zalo on the shop's phone")
            self.driver.click(f'[{SYNC_ATTR}="1"]')
            self.sleep(self.settle_seconds)
            return True
        syncing = page.sync_popup or page.sync_running
        if syncing and not self._syncing:
            log.info("sync_started popup=%s", page.sync_popup)
        if self._syncing and not syncing:  # chats that were empty may have messages now
            log.info("sync_ended: opening every chat again")
            self._start_round()
        self._syncing = syncing
        return page.sync_popup


class AllChatsPoller:
    """Wraps the adapter: reads the open chat if it is wanted, then moves on to the next one."""

    def __init__(self, adapter: ZaloWebAdapter, switcher: ChatSwitcher) -> None:
        self.adapter = adapter
        self.switcher = switcher

    def poll(self) -> PollResult:
        page, failure = self.adapter.read_page()
        try:
            if failure is not None:
                # One chat that is empty or cannot be parsed must not hold up the others.
                if failure.state in (ReaderStatus.NO_CHAT_OPEN, ReaderStatus.SELECTOR_DRIFT):
                    self.switcher.open_next(None)
                elif failure.state is ReaderStatus.LOGIN_REQUIRED:
                    self.switcher.reset()
                return failure
            assert page is not None and page.conversation is not None
            conv = page.conversation
            if not self.switcher.chats.wants(conv.title, is_group=conv.is_group):
                self.adapter.forget_chat()  # the chat read before it may miss messages: read its history again
                self.switcher.open_next(conv.key)
                return PollResult(ReaderStatus.READY)
            result = self.adapter.poll_page(page)
            if result.state is ReaderStatus.READY and result.complete:
                self.switcher.open_next(conv.key)
            return result
        except BrowserError as exc:
            log.error("chat_switch_failed error=%s", exc)
            return PollResult(ReaderStatus.BROWSER_FAILED)

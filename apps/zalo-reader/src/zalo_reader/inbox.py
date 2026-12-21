"""Read every conversation of the restaurant's Zalo account, not one chosen chat.

Any message that reaches the account is a reason to look at it as a preorder, so the reader is not tied to a group:
it reads the open chat, then opens the next conversation that shows an unread mark, group or private alike. A chat
that is open does not show a mark for its own new messages, so it is read on every poll while it stays open.
With no chat open it opens the first one in the list.

The conversation list is virtualized: only the chats in view are in the page, and a few busy groups fill it. So the
reader lists from Zalo's "Chưa đọc" tab, where every unread chat is at the top however long the full list is. Zalo
also puts a pseudo-chat in the list, "Tin nhắn từ người lạ" (`stranger_box`): opening it filters the list to the
strangers' chats, which are customers too. The reader reads those, then removes the filter so the list is whole again.

JS only lists the conversations and tags the chosen one; the choice is made here and the click is real browser
input (playwright-cli). Chat titles are never logged: they name the customers.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from enum import Enum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from zalo_reader.adapter import PollResult, ZaloWebAdapter
from zalo_reader.browser import BrowserError
from zalo_reader.events import ReaderStatus

log = logging.getLogger(__name__)

TARGET_ATTR = "data-zoa-target"


class Conversation(BaseModel):
    model_config = ConfigDict(extra="ignore")
    index: int
    id: str = ""
    unread: bool = False


def next_to_open(items: list[Conversation], open_key: str | None) -> Conversation | None:
    """The first unread conversation other than the open one; with no chat open (`open_key` None), the first one."""
    if open_key is None:
        return items[0] if items else None
    return next((c for c in items if c.unread and c.id != open_key), None)


class Next(Enum):
    CLICKED = "clicked"  # a chat was opened, or the list was put in the view that shows the unread chats
    NOTHING_UNREAD = "nothing_unread"  # the list was read and no other chat is waiting
    NO_LIST = "no_list"  # the conversation list is not in the page (yet)


class ListView(BaseModel):
    model_config = ConfigDict(extra="ignore")
    ready: bool = False
    filtered: bool = False  # a label filter ("Người lạ") is on: the list holds only those chats
    unread_tab: bool = True  # the "Chưa đọc" tab is the selected one
    items: list[Conversation] = []


class InputDriver(Protocol):
    def eval_json(self, js: str) -> object: ...
    def click(self, selector: str) -> None: ...


def list_script(selectors: dict[str, str]) -> str:
    return (
        "() => {\n"
        f"const SEL = {json.dumps(selectors, ensure_ascii=False)};\n"
        f"document.querySelectorAll('[{TARGET_ATTR}]').forEach(e => e.removeAttribute('{TARGET_ATTR}'));\n"
        "const items = Array.from(document.querySelectorAll(SEL.chat_list_item));\n"
        "const tab = document.querySelector(SEL.conv_tab_unread);\n"
        "return JSON.stringify({ready: !!document.querySelector(SEL.chat_list_container),\n"
        "  filtered: !!document.querySelector(SEL.conv_label_filter_close),\n"
        "  unread_tab: !tab || tab.classList.contains(SEL.conv_tab_selected),\n"
        "  items: items.map((e, i) => ({index: i,\n"
        "    id: e.getAttribute(SEL.conv_item_id_attr) || '',\n"
        "    unread: !!e.querySelector(SEL.conv_item_unread)}))});\n"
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


class ChatSwitcher:
    def __init__(
        self,
        driver: InputDriver,
        selectors: dict[str, str],
        *,
        settle_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.driver = driver
        self.sel = selectors
        self.settle_seconds = settle_seconds
        self.sleep = sleep

    def open_next(self, open_key: str | None) -> Next:
        """Click the next conversation to read. CLICKED when one was clicked; the next read shows which chat is open."""
        raw = self.driver.eval_json(list_script(self.sel))
        try:
            view = ListView.model_validate(raw)
        except ValidationError:
            view = ListView()
        if not view.ready:
            return Next.NO_LIST
        if not view.filtered and not view.unread_tab:  # unread chats first: they are what is waiting to be read
            log.info("chat_switch result=unread_tab")
            self._click(self.sel["conv_tab_unread"])
            return Next.CLICKED
        chosen = next_to_open(view.items, open_key)
        log.log(
            logging.INFO if chosen else logging.DEBUG,
            "chat_switch listed=%d unread=%d filtered=%s stranger_box=%s",
            len(view.items),
            sum(c.unread for c in view.items),
            view.filtered,
            chosen is not None and chosen.id == self.sel["conv_stranger_box_id"],
        )
        if chosen is None:
            if view.filtered:  # the strangers are read: show the whole list again
                self._click(self.sel["conv_label_filter_close"])
                return Next.CLICKED
            return Next.NOTHING_UNREAD
        marked = self.driver.eval_json(mark_script(self.sel, chosen.index, chosen.id))
        if not (isinstance(marked, dict) and marked.get("ok")):
            log.info("chat_switch result=list_changed")
            return Next.NOTHING_UNREAD
        self._click(f'[{TARGET_ATTR}="1"]')
        return Next.CLICKED

    def _click(self, selector: str) -> None:
        self.driver.click(selector)
        self.sleep(self.settle_seconds)


class AllChatsPoller:
    """Wraps the adapter: reads the open chat, then moves on to the next unread one."""

    def __init__(self, adapter: ZaloWebAdapter, switcher: ChatSwitcher) -> None:
        self.adapter = adapter
        self.switcher = switcher

    def poll(self) -> PollResult:
        page, failure = self.adapter.read_page()
        try:
            if failure is not None:
                if failure.state is ReaderStatus.NO_CHAT_OPEN:
                    # nothing is unread and no chat is open: there is nothing to read, and the reader is working
                    if self.switcher.open_next(None) is Next.NOTHING_UNREAD:
                        return PollResult(ReaderStatus.READY)
                return failure
            assert page is not None and page.conversation is not None
            result = self.adapter.poll_page(page)
            if result.state is ReaderStatus.READY:
                self.switcher.open_next(page.conversation.key)
            return result
        except BrowserError as exc:
            log.error("chat_switch_failed error=%s", exc)
            return PollResult(ReaderStatus.BROWSER_FAILED)

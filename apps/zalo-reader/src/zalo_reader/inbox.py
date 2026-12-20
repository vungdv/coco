"""Read every conversation of the restaurant's Zalo account, not one chosen chat.

Any message that reaches the account is a reason to look at it as a preorder, so the reader is not tied to a group:
it reads the open chat, then opens the next conversation that shows an unread mark, group or private alike. A chat
that is open does not show a mark for its own new messages, so it is read on every poll while it stays open.
With no chat open it opens the first one in the list.

JS only lists the conversations and tags the chosen one; the choice is made here and the click is real browser
input (playwright-cli). Chat titles are never logged: they name the customers.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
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


class InputDriver(Protocol):
    def eval_json(self, js: str) -> object: ...
    def click(self, selector: str) -> None: ...


def list_script(selectors: dict[str, str]) -> str:
    return (
        "() => {\n"
        f"const SEL = {json.dumps(selectors, ensure_ascii=False)};\n"
        f"document.querySelectorAll('[{TARGET_ATTR}]').forEach(e => e.removeAttribute('{TARGET_ATTR}'));\n"
        "const items = Array.from(document.querySelectorAll(SEL.chat_list_item));\n"
        "return JSON.stringify(items.map((e, i) => ({index: i,\n"
        "  id: e.getAttribute(SEL.conv_item_id_attr) || '',\n"
        "  unread: !!e.querySelector(SEL.conv_item_unread)})));\n"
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

    def open_next(self, open_key: str | None) -> bool:
        """Click the next conversation to read. True when one was clicked; the next read shows which chat is open."""
        raw = self.driver.eval_json(list_script(self.sel))
        try:
            items = [Conversation.model_validate(c) for c in raw] if isinstance(raw, list) else []
        except ValidationError:
            items = []
        chosen = next_to_open(items, open_key)
        log.info(
            "chat_switch listed=%d unread=%d chosen=%s", len(items), sum(c.unread for c in items), chosen is not None
        )
        if chosen is None:
            return False
        marked = self.driver.eval_json(mark_script(self.sel, chosen.index, chosen.id))
        if not (isinstance(marked, dict) and marked.get("ok")):
            log.info("chat_switch result=list_changed")
            return False
        self.driver.click(f'[{TARGET_ATTR}="1"]')
        self.sleep(self.settle_seconds)
        return True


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
                    self.switcher.open_next(None)
                return failure
            assert page is not None and page.conversation is not None
            result = self.adapter.poll_page(page)
            if result.state is ReaderStatus.READY:
                self.switcher.open_next(page.conversation.key)
            return result
        except BrowserError as exc:
            log.error("chat_switch_failed error=%s", exc)
            return PollResult(ReaderStatus.BROWSER_FAILED)

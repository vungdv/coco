"""Page-state machine over Zalo Web: read the open chat, backfill its history, map bubbles to `Message`s.

Ported from the zalo-adater spike (`adapter.py`). Changes for the push design:
- the history of a chat is backfilled when it is first seen, down to the start of the window. Later, only the part
  after the newest message already read is scrolled (the watermark of that chat): coming back to a chat, or messages
  that arrived while the history was being read, never cost a whole window again and never leave a hole. The event
  queue holds what was emitted, and a restart backfills again;
- every message read is emitted, also one read before: it is published again and the queue stores a known key
  once (order-intake 1.2); there is no ack;
- a sender with no display name is "" (FR-4) instead of the numeric uid; the uid itself is kept apart as
  `sender_id`, a stable customer identity that survives a change of display name;
- a bubble whose time cannot be read (sent_at_ms 0, or before 2020) is never emitted and so never acked: it is
  logged as time_unknown and read again later (FR-6a, AC-26). If it was only reached by scrolling up, the history
  is read again after `rebackfill_seconds`. It is never given a default time.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import ValidationError

from zalo_reader.browser import BrowserError, Driver
from zalo_reader.events import VN_TZ, IgnoredMessage, IgnoredReason, Message, ReaderStatus
from zalo_reader.reader import Conversation, PageState, ReaderMessage

log = logging.getLogger(__name__)

EARLIEST_MS = 1_577_811_600_000  # 2020-01-01 00:00 +07:00: anything earlier is not a real Zalo message time
WATERMARK_OVERLAP_MS = 60_000  # a catch-up scrolls this far past the newest message read, so no message is missed


def _sender_id(raw: ReaderMessage) -> str:
    """The sender's Zalo user id from the bubble's data-qid, or "" when there is none to trust.

    Own messages get "": an owner typing an order for a customer must not be keyed to the owner's account.
    """
    uid = raw.sender_uid.strip()
    if raw.is_self or uid in ("", "0", "unknown"):  # "unknown" = bubble without a data-qid (reader.js)
        return ""
    return uid


@dataclass(frozen=True)
class PollResult:
    state: ReaderStatus
    messages: list[Message] = field(default_factory=list)
    ignored: list[IgnoredMessage] = field(default_factory=list)  # seen inside the window, but not in `messages`


class ZaloWebAdapter:
    def __init__(
        self,
        driver: Driver,
        reader_script: str,
        *,
        scroll_script: Callable[[int | None], str] | None = None,
        backfill_max_steps: int = 500,
        backfill_time: timedelta = timedelta(hours=1),  # only read this far back; 0 = the whole history
        clock: Callable[[], float] = time.time,
        settle_seconds: float = 0.6,
        sleep: Callable[[float], None] = time.sleep,
        rebackfill_seconds: float = 300.0,
    ) -> None:
        self.driver = driver
        self.reader_script = reader_script
        self.scroll_script = scroll_script  # None disables backfill (only the visible messages are read)
        self.backfill_max_steps = backfill_max_steps
        self.backfill_time = backfill_time
        self.clock = clock
        self.settle_seconds = settle_seconds
        self.sleep = sleep
        self.rebackfill_seconds = rebackfill_seconds
        self._watermark: dict[str, int] = {}  # conversation key -> time of the newest message read (0 = chat was empty)
        self._rebackfill_at: float | None = None  # set when the history held bubbles with no readable time

    def read_page(self) -> tuple[PageState | None, PollResult | None]:
        """Read the page once. Returns (page, None) when a chat is readable, else (None, the state to report)."""
        try:
            value = self.driver.eval_json(self.reader_script)
        except BrowserError as exc:
            return None, PollResult(self._browser_failed(exc))
        try:
            page = PageState.model_validate(value)
        except ValidationError as exc:
            log.warning("selector_drift reason=unexpected_shape errors=%d", exc.error_count())
            return None, PollResult(ReaderStatus.SELECTOR_DRIFT)
        if page.state == "LOGIN":
            return None, PollResult(ReaderStatus.LOGIN_REQUIRED)
        if page.state == "ERROR" or page.drift:
            log.warning("selector_drift reason=%s", page.drift or "reader_error")
            return None, PollResult(ReaderStatus.SELECTOR_DRIFT)
        if page.state == "NO_CHAT":
            if page.rendered_bubbles > 0:  # bubbles render but no chat was recognised
                log.warning("selector_drift reason=bubbles_without_chat bubbles=%d", page.rendered_bubbles)
                return None, PollResult(ReaderStatus.SELECTOR_DRIFT)
            return None, PollResult(ReaderStatus.NO_CHAT_OPEN)
        if page.conversation is None:
            log.warning("selector_drift reason=no_conversation_key")
            return None, PollResult(ReaderStatus.SELECTOR_DRIFT)
        if not page.messages and page.rendered_bubbles > 0:
            log.warning("selector_drift reason=bubbles_not_parsed bubbles=%d", page.rendered_bubbles)
            return None, PollResult(ReaderStatus.SELECTOR_DRIFT)
        return page, None

    def poll(self) -> PollResult:
        page, failure = self.read_page()
        if failure is not None:
            return failure
        assert page is not None and page.conversation is not None
        return self.poll_page(page)

    def poll_page(self, page: PageState) -> PollResult:
        """Messages of an already-read page, with the chat's history the first time the chat is seen."""
        assert page.conversation is not None
        conv = page.conversation
        raws: list[ReaderMessage] = list(page.messages)
        senders = dict(page.senders)
        due = self._rebackfill_at is not None and self.clock() >= self._rebackfill_at
        mark = self._watermark.get(conv.key)
        times = [m.sent_at_ms for m in raws if m.sent_at_ms >= EARLIEST_MS]
        gap = mark is not None and bool(times) and min(times) > mark  # what is on screen starts after what was read
        if self.scroll_script is not None and (mark is None or gap or due):
            reason = "chat_opened" if mark is None else "time_unknown_retry" if due else "catch_up"
            log.info("history_read key=%s window=%s reason=%s", conv.key, self.backfill_time, reason)
            catch_up = mark is not None and not due
            cutoff_ms = max(self._cutoff_ms(), mark - WATERMARK_OVERLAP_MS) if catch_up and mark else None
            try:
                full, senders = self._backfill(page, cutoff_ms)
            except BrowserError as exc:
                return PollResult(self._browser_failed(exc))
            if full is None:  # the user switched chat while reading; start over on the next poll
                return PollResult(ReaderStatus.READY)
            raws = full
            unknown = sum(1 for m in full if m.kind == "text" and m.sent_at_ms < EARLIEST_MS)
            self._rebackfill_at = self.clock() + self.rebackfill_seconds if unknown else None
        read = [m.sent_at_ms for m in raws if m.sent_at_ms >= EARLIEST_MS]
        self._watermark[conv.key] = max([mark or 0, *read])
        raws = self._within_window(raws)  # the visible messages too: a quiet chat shows old bubbles
        return PollResult(ReaderStatus.READY, *self._to_messages(conv, senders, raws))

    def _cutoff_ms(self) -> int:
        return int((self.clock() - self.backfill_time.total_seconds()) * 1000) if self.backfill_time else 0

    def _within_window(self, raws: list[ReaderMessage]) -> list[ReaderMessage]:
        cutoff_ms = self._cutoff_ms()
        # messages without a timestamp (0) are kept: their age is unknown
        return [m for m in raws if m.sent_at_ms == 0 or m.sent_at_ms >= cutoff_ms]

    def _backfill(
        self, first: PageState, cutoff_ms: int | None = None
    ) -> tuple[list[ReaderMessage] | None, dict[str, str]]:
        """Scroll up to `cutoff_ms` (default: the start of the window), collecting every bubble the virtualized list
        mounts on the way."""
        assert self.scroll_script is not None and first.conversation is not None
        key = first.conversation.key
        collected = {m.message_key: m for m in first.messages}
        senders = dict(first.senders)
        step_px = -max(int(first.client_height * 0.8), 200)
        cutoff_ms = self._cutoff_ms() if cutoff_ms is None else cutoff_ms
        stalls = 0
        try:
            for _ in range(self.backfill_max_steps):
                self.driver.eval_json(self.scroll_script(step_px))
                self.sleep(self.settle_seconds)
                page, _ = self.read_page()
                if page is None or page.conversation is None or page.conversation.key != key:
                    log.info(
                        "backfill_aborted key=%s reason=%s", key, "unreadable" if page is None else "chat_switched"
                    )
                    return None, {}
                before = len(collected)
                collected.update({m.message_key: m for m in page.messages})
                senders.update(page.senders)
                at_top = page.scroll_top <= 1
                stalls = stalls + 1 if at_top and len(collected) == before else 0
                known = [m.sent_at_ms for m in collected.values() if m.sent_at_ms > 0]
                if cutoff_ms and known and min(known) < cutoff_ms:  # reached messages older than the window
                    break
                if stalls >= 2:  # at the top and nothing more loaded after waiting
                    break
            else:
                log.warning("backfill_step_limit key=%s steps=%d", key, self.backfill_max_steps)
        finally:
            try:
                self.driver.eval_json(self.scroll_script(None))  # leave the chat at the newest message
            except BrowserError as exc:
                log.warning("backfill_scroll_back_failed error=%s", exc)
        return list(collected.values()), senders

    def _to_messages(
        self, conv: Conversation, senders: dict[str, str], raws: list[ReaderMessage]
    ) -> tuple[list[Message], list[IgnoredMessage]]:
        title = " ".join((conv.title or "").split())  # Zalo Web spaces a title with no-break spaces (U+00A0)
        out: list[Message] = []
        ignored: list[IgnoredMessage] = []
        for raw in sorted(raws, key=lambda m: m.sent_at_ms):
            key = f"{conv.key}/{raw.message_key}"
            if raw.kind != "text" or not raw.text:
                ignored.append(IgnoredMessage(key, IgnoredReason.NOT_TEXT))
                continue
            if raw.sent_at_ms < EARLIEST_MS:  # not emitted, so not queued: read again once the bubble has a time
                log.warning("time_unknown key=%s", key)
                ignored.append(IgnoredMessage(key, IgnoredReason.NO_TIME))
                continue
            try:
                sent_at = datetime.fromtimestamp(raw.sent_at_ms / 1000, VN_TZ)
            except (OverflowError, OSError, ValueError):  # a time no date can hold: the bubble was misread
                log.warning("message_unreadable key=%s reason=time_out_of_range", key)
                ignored.append(IgnoredMessage(key, IgnoredReason.UNREADABLE))
                continue
            sender = (
                raw.sender
                or senders.get(raw.sender_uid)
                or (None if raw.is_self or conv.is_group else conv.title)
                or ""  # only a numeric uid is known (FR-4)
            )
            out.append(
                Message(
                    key=key,
                    chat=title,
                    sender=sender,
                    is_self=raw.is_self,
                    text=raw.text,
                    sent_at=sent_at,
                    sender_id=_sender_id(raw),
                    is_group=conv.is_group,
                )
            )
        return out, ignored

    def _browser_failed(self, exc: BrowserError) -> ReaderStatus:
        log.error("browser_failed error=%s", exc)
        return ReaderStatus.BROWSER_FAILED

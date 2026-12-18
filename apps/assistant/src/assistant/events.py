"""Shared data types: the messages, orders and results passed between the channels, the Order Assistant and the Order
API client (preorder 2.design.md, order-intake 2.design.md).

Data only, no logic beyond `PipelineState.for_publisher`, the state for a refused send.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum

# Vietnam has no daylight saving time, so a fixed offset is exact and needs no tz database.
VN_TZ = timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")


class FailureKind(StrEnum):
    SYSTEMIC = "SYSTEMIC"  # nothing works until fixed (Ollama down, Supabase unreachable or 401): retry forever
    PER_MESSAGE = "PER_MESSAGE"  # this one input keeps failing (e.g. an Ollama timeout): retry up to MAX_ATTEMPTS
    PERMANENT = "PERMANENT"  # will never pass (400/405/422, unusable model output): never retried


class ReaderStatus(StrEnum):
    READY = "READY"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    CHAT_NOT_FOUND = "CHAT_NOT_FOUND"
    NO_CHAT_OPEN = "NO_CHAT_OPEN"
    SELECTOR_DRIFT = "SELECTOR_DRIFT"
    BROWSER_FAILED = "BROWSER_FAILED"
    NOT_RUNNING = "NOT_RUNNING"  # no state in the last 3 minutes: the Assistant's word, never published by the reader


class Op(StrEnum):
    """What a message does to the customer's order for that day (spec v2 §2, backend spec v2 §2)."""

    ADD = "add"  # a new order, or more portions
    REDUCE = "reduce"  # fewer portions by qty
    SET = "set"  # the total becomes qty
    CANCEL = "cancel"  # the whole order is off (no qty)
    NOTE = "note"  # words about the order that change no portions ("ít cơm nhé"); no qty (spec preorder 4.10)
    DELETE = "delete"  # the order was a mistake (no qty); only chef voice commands send it (spec v3)


class PipelineState(StrEnum):
    OK = "OK"
    PUBLISHER_UNAUTHORIZED = "PUBLISHER_UNAUTHORIZED"
    PUBLISHER_UNAVAILABLE = "PUBLISHER_UNAVAILABLE"
    EXTRACTOR_UNAVAILABLE = "EXTRACTOR_UNAVAILABLE"

    @classmethod
    def for_publisher(cls, status: int | None) -> PipelineState:
        """The state for a send the Order API or the queue refused, from its HTTP status (None: no
        answer): 401 or 403 is a key that is wrong or revoked, anything else an API that is down or overloaded."""
        return cls.PUBLISHER_UNAUTHORIZED if status in (401, 403) else cls.PUBLISHER_UNAVAILABLE


@dataclass(frozen=True)
class Message:
    """One Zalo text message. `key` is the Zalo message key, the idempotency key end to end (FR-7)."""

    key: str
    chat: str
    sender: str  # display name; "" when only a numeric uid is known (FR-4)
    is_self: bool
    text: str = field(repr=False)  # never logged (NFR-3)
    sent_at: datetime  # tz-aware, Asia/Ho_Chi_Minh, always known (FR-6a)
    sender_id: str = ""  # Zalo user id of the sender: stable when the display name changes; "" when unknown or own


@dataclass(frozen=True)
class Order:
    """One line on a customer's order: the change one message asks for (spec v2 Z1)."""

    key: str
    who: str
    qty: int | None  # portions for add/reduce/set; None for cancel and note
    date: str  # YYYY-MM-DD
    message: str = field(repr=False)
    placed_at: datetime  # when the customer sent the message (Message.sent_at), tz-aware
    customer_id: str = ""  # the backend's full customer id ("zalo:<uid>"); "" when unknown
    op: Op = Op.ADD
    source: str = "zalo"  # with `key`, the backend's idempotency key
    # The line is a customer's, so as a note (or the note it falls back to) it opens the order when none is open
    # (order-ledger 4.4, spec preorder 2.6). Never for the shop's own messages (5.5).
    opens_order: bool = False
    # What the ledger stores, in the same write, when a reduce, set or cancel finds nothing open (order-ledger 10);
    # None keeps `no_open_order`. Only ADD or NOTE.
    on_no_open_order: Op | None = None
    unclear: str = ""  # a note the message was not clear enough for: the reason, a fixed phrase, never text (2.6)


# --- Zalo reader -> Zalo channel ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class MessageReceived:
    message: Message


@dataclass(frozen=True)
class ReaderState:
    state: ReaderStatus
    fatal: bool = False  # True when the reader gave up (browser restarts exhausted) and exited


Event = MessageReceived | ReaderState


# --- Order API client -> Order Assistant ----------------------------------------------------------------------------


@dataclass(frozen=True)
class OrderPublished:
    key: str
    body: dict | None = field(default=None, compare=False, repr=False)  # the API response (spec v3 §5.2)


@dataclass(frozen=True)
class PublishFailed:
    key: str
    kind: FailureKind
    status: int | None = None  # HTTP status, None for a network error
    reason: str = ""


@dataclass(frozen=True)
class OrderNotApplied:
    """The backend stored nothing: there was no open order to reduce, set, cancel, delete or note (spec v2 Z8)."""

    key: str
    reason: str


PublishResult = OrderPublished | OrderNotApplied | PublishFailed

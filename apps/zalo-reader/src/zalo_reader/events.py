"""What the reader reads and reports: Zalo messages and its own state. Data only, no logic."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum

# Vietnam has no daylight saving time, so a fixed offset is exact and needs no tz database.
VN_TZ = timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")


class ReaderStatus(StrEnum):
    READY = "READY"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    CHAT_NOT_FOUND = "CHAT_NOT_FOUND"
    NO_CHAT_OPEN = "NO_CHAT_OPEN"
    SELECTOR_DRIFT = "SELECTOR_DRIFT"
    BROWSER_FAILED = "BROWSER_FAILED"


@dataclass(frozen=True)
class Message:
    """One Zalo text message. `key` is the Zalo message key, the idempotency key end to end."""

    key: str
    chat: str  # the chat's title as Zalo Web shows it: the group's name, or the contact's in a private chat; "" unknown
    sender: str  # display name; "" when only a numeric uid is known
    is_self: bool
    text: str = field(repr=False)  # never logged
    sent_at: datetime  # tz-aware, Asia/Ho_Chi_Minh, always known
    sender_id: str = ""  # Zalo user id of the sender: stable when the display name changes; "" when unknown or own
    is_group: bool = False  # a group chat; False is a private chat with one person


class IgnoredReason(StrEnum):
    """Why a message the reader saw was not passed on."""

    NOT_TEXT = "not_text"  # a photo, a sticker, a voice message, or a bubble with no text in it
    UNREADABLE = "unreadable"  # it cannot be a valid event
    NO_TIME = "no_time"  # when it was sent is not known (yet)


@dataclass(frozen=True)
class IgnoredMessage:
    key: str
    reason: IgnoredReason


@dataclass(frozen=True)
class LoginQr:
    """The QR code Zalo Web shows for logging in. A credential while it is valid: never logged."""

    image: str = field(repr=False)  # a PNG data URL
    captured_at: datetime  # tz-aware
    expires_at: datetime  # tz-aware, after captured_at

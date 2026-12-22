"""The guard of a spoken command: the name, the operation and the number must be in the chef's words.

A wrong action changes someone's food, while a refusal only costs the chef a second try. So whatever the words do not
plainly say is blocked. The name is cut out before looking for other words, because "Huy" (plain "huỷ"), "Mai"
(tomorrow) and "Ba" (three) are names too.
"""

import re
import unicodedata
from dataclasses import replace
from datetime import date

from assistant.decision import Blocked, Decision, KitchenCommand, VoiceOp
from assistant.event import CloudEvent
from assistant.vietnamese import VN_TZ
from assistant.vietnamese.day_words import resolve
from assistant.vietnamese.words import REPLY_WORDS, forms, plain, tokens

MAX_QTY = 99
TITLES = frozenset({"chị", "anh", "em", "cô", "chú", "bác", "bà", "ông", "bạn"})  # plain "ba" and "chi" are names
_TOKEN = re.compile(r"\w+")

OP_WORDS: dict[VoiceOp, frozenset[str]] = {
    "add": forms("thêm"),
    "reduce": forms("bớt", "giảm", "trừ"),
    "cancel": forms("huỷ", "hủy"),
    "delete": forms("xoá", "xóa"),
}
DIGITS = {
    word: value
    for value, names in enumerate(
        (
            ("một", "mốt"),
            ("hai",),
            ("ba",),
            ("bốn", "tư"),
            ("năm", "lăm"),
            ("sáu",),
            ("bảy", "bẩy"),
            ("tám",),
            ("chín",),
        ),
        start=1,
    )
    for word in forms(*names)
}
TEN, TENS = forms("mười"), forms("mươi")


def without_name(transcript: str, name: str) -> str | None:
    """The transcript with the name cut out, or None when the name is not written in it (accents optional)."""
    found = list(_TOKEN.finditer(transcript))
    said = [plain(m.group()) for m in found]
    wanted = [plain(t) for t in tokens(name)]
    if not wanted:
        return None
    for i in range(len(said) - len(wanted) + 1):
        if said[i : i + len(wanted)] == wanted:
            return transcript[: found[i].start()] + " " + transcript[found[i + len(wanted) - 1].end() :]
    return None


def numbers(text: str) -> list[int]:
    """Every number written in the text: digits ("4", "4s") and number words, "mười hai" and "hai mươi" included."""
    words = tokens(text)
    out: list[int] = []
    i = 0
    while i < len(words):
        t = words[i]
        digits = re.match(r"\d+", t)
        if digits:
            out.append(int(digits.group()))
        elif t in TEN or (t in DIGITS and i + 1 < len(words) and words[i + 1] in TENS):
            if t in TEN:
                value = 10
            else:
                value = DIGITS[t] * 10
                i += 1
            if i + 1 < len(words) and words[i + 1] in DIGITS:
                value += DIGITS[words[i + 1]]
                i += 1
            out.append(value)
        elif t in DIGITS:
            out.append(DIGITS[t])
        i += 1
    return out


def said_ops(text: str) -> set[VoiceOp]:
    words = tokens(text)
    found = {op for op, ways in OP_WORDS.items() if ways & set(words)}
    if any(a in forms("không") and b in forms("lấy") for a, b in zip(words, words[1:], strict=False)):
        found.add("cancel")
    return found


def spoken(event: CloudEvent) -> tuple[str, date, date]:
    """The chef's words, the day in Vietnam they were spoken, and the day on the screen. Raises ValueError when the
    event does not say."""
    data = event.data if isinstance(event.data, dict) else {}
    words, on_screen = data.get("transcript"), data.get("delivery_date")
    if event.time is None or not isinstance(words, str) or not isinstance(on_screen, str):
        raise ValueError(f"an {event.type} event needs a time, a transcript and a delivery_date")
    return unicodedata.normalize("NFC", words), event.time.astimezone(VN_TZ).date(), date.fromisoformat(on_screen)


def before(event: CloudEvent) -> Blocked | None:
    words, _, _ = spoken(event)
    return Blocked("injection") if REPLY_WORDS.search(words) else None


def after(event: CloudEvent, decision: Decision) -> Decision:
    if not isinstance(decision, KitchenCommand):
        return decision
    words, said_on, on_screen = spoken(event)
    name = unicodedata.normalize("NFC", decision.customer)
    rest = without_name(words, name)
    if rest is None or name.strip().lower() in TITLES:  # "huỷ đơn đi em" names nobody
        return Blocked("name not said")
    ops = said_ops(rest)
    if decision.op == "cancel" and not ops:  # "Lê Hương 0 suất": a total of 0 is a cancel (voice-commands 3.11)
        decision = replace(decision, op="total", qty=0)
    if ops != ({decision.op} if decision.op != "total" else set()):
        return Blocked("unclear change")
    day = resolve(rest, said_on, 366)
    if day.reason or day.date not in (None, on_screen):  # voice-commands 2.2
        return Blocked("another day")
    if day.date is not None:  # the digits of "ngày 28" or "thứ 7" are not the quantity
        rest = re.sub(r"(?i)\b(ngày|ngay|thứ|thu)\s+\w+|\d+/\d+(/\d+)?", " ", rest)
    said = set(numbers(rest))
    if decision.op in ("cancel", "delete"):  # "huỷ 1 phần" does not cancel the whole order
        return Blocked("bad quantity") if said else replace(decision, qty=None)
    lowest = 0 if decision.op == "total" else 1
    if decision.qty is None or not lowest <= decision.qty <= MAX_QTY or said != {decision.qty}:
        return Blocked("bad quantity")
    return replace(decision, op="cancel", qty=None) if decision.qty == 0 else decision

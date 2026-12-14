"""Day words of spec §1.4 found in the message text and resolved in code (T4a). Pure functions, no I/O.

The model is asked for a date too, but the stored date always comes from here: the resolved date when the message
names one day, the created date when it names none, and NotAnOrder when it names a past day, an invalid date, more
than one different day, or a day beyond the horizon.

Vietnamese is matched with and without diacritics, but only as a whole: a word matches when written exactly with its
diacritics or fully without them. So "mai" (tomorrow) does not match "mãi" or "mái", and "nay" (today) does not match
"này" (this). Plain forms that collide with common words need context: "mot" (= "một", one) is a day word only
before a quantity or an order word, like "kia".
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from functools import partial

from zalo_order_assistant.order_assistant.language.calendar import (
    INVALID_DATE,
    PAST_DAY,
    check_range,
    day_month,
    day_of_month,
    next_weekday,
    plus_days,
)
from zalo_order_assistant.order_assistant.language.words import forms

SEVERAL_DATES = "several dates"

WEEKDAYS = {  # date.weekday()
    **{w: 0 for w in forms("hai", "2")},
    **{w: 1 for w in forms("ba", "3")},
    **{w: 2 for w in forms("tư", "4")},
    **{w: 3 for w in forms("năm", "5")},
    **{w: 4 for w in forms("sáu", "6")},
    **{w: 5 for w in forms("bảy", "bẩy", "7")},
}
SHORT_WEEKDAYS = {"t2": 0, "t3": 1, "t4": 2, "t5": 3, "t6": 4, "t7": 5, "cn": 6}
NUMBER_WORDS = forms("một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín", "mười")
ORDER_WORDS = forms(
    "đặt",
    "lấy",
    "cho",
    "order",
    "book",
    "đăng",
    "ship",
    "giao",
    "xin",
    "để",
    # change words (spec v2 §4.1): "kia hủy nhé", "kia bớt 1 phần"
    "hủy",
    "bớt",
    "giảm",
    "thêm",
    "sửa",
    "đổi",
    "chốt",
)
# "kia" after these is "that one" / "over there", never a day: "cái kia", "bên kia", "phần kia"
NOT_DAY_BEFORE_KIA = forms(
    "cái",
    "bên",
    "phía",
    "đằng",
    "chỗ",
    "người",
    "món",
    "loại",
    "phần",
    "hộp",
    "suất",
    "xuất",
    "đơn",
    "con",
    "chiếc",
    "nhà",
    "bàn",
    "đó",
    "ấy",
)
VOCATIVE = forms("ơi")

DayOf = Callable[[date], date]  # the day a word names, from the message's created date


def _pairs(firsts: tuple[str, ...], seconds: tuple[str, ...], day: DayOf | None) -> dict[tuple[str, str], DayOf | None]:
    return {(a, b): day for a in forms(*firsts) for b in forms(*seconds)}


# Two words with a fixed meaning. None: a past day.
FIXED_PAIRS: dict[tuple[str, str], DayOf | None] = {
    **_pairs(("hôm", "bữa"), ("qua", "kia"), None),
    **_pairs(("tuần",), ("trước",), None),
    **_pairs(("hôm",), ("nay",), lambda created: created),
    **_pairs(("ngày",), ("mai",), lambda created: plus_days(created, 1)),
    **_pairs(("ngày",), ("kia", "mốt"), lambda created: plus_days(created, 2)),
    **_pairs(("chủ",), ("nhật",), lambda created: next_weekday(created, 6)),
}
# One word with a fixed meaning, written exactly so: "nay" (today) is not "này" (this).
FIXED_WORDS: dict[str, DayOf] = {
    **{w: partial(next_weekday, weekday=wd) for w, wd in SHORT_WEEKDAYS.items()},
    "nay": lambda created: created,
}

_DM = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])")
_TOKEN = re.compile(r"\w+", re.UNICODE)
_CLAUSE_BREAK = re.compile(r"[,.;:!?\n()\-]")


@dataclass
class _Tok:
    text: str  # lowercase, with diacritics
    raw: str  # as written
    clause_start: bool

    def is_(self, *words: str) -> bool:
        """Exactly one of `words`, written with its diacritics or fully without them."""
        return self.text in forms(*words)

    @property
    def is_quantity(self) -> bool:
        return self.text[:1].isdigit() or self.text in NUMBER_WORDS


@dataclass
class Scan:
    dates: list[date] = field(default_factory=list)
    past: bool = False
    invalid: bool = False

    def add(self, d: date | None) -> None:
        if d is None:
            self.invalid = True
        elif d not in self.dates:
            self.dates.append(d)


def _tokens(text: str) -> list[_Tok]:
    out: list[_Tok] = []
    last_end = 0
    for m in _TOKEN.finditer(text):
        gap = text[last_end : m.start()]
        out.append(_Tok(m.group().lower(), m.group(), not out or bool(_CLAUSE_BREAK.search(gap))))
        last_end = m.end()
    return out


def _before_quantity_or_order(toks: list[_Tok], i: int) -> bool:
    nxt = toks[i + 1] if i + 1 < len(toks) else None
    return nxt is not None and not nxt.clause_start and (nxt.is_quantity or nxt.text in ORDER_WORDS)


def _is_name_mai(toks: list[_Tok], i: int) -> bool:
    """'chị Mai ơi', 'cho Mai 2 phần': a person called Mai, not 'tomorrow'."""
    t = toks[i]
    nxt = toks[i + 1] if i + 1 < len(toks) else None
    if nxt is not None and nxt.text in VOCATIVE:
        return True
    return t.raw[:1].isupper() and not t.clause_start


def _days_by_context(toks: list[_Tok], i: int) -> int | None:
    """Days after the created date for 'mai', 'mốt'/'mot' and 'kia', when the words around make them day words."""
    t = toks[i]
    if t.text == "mai":
        return None if _is_name_mai(toks, i) else 1
    if t.text == "mốt" or (t.text == "mot" and _before_quantity_or_order(toks, i)):
        return 2
    if (
        t.text == "kia"
        and _before_quantity_or_order(toks, i)
        and (t.clause_start or toks[i - 1].text not in NOT_DAY_BEFORE_KIA)
    ):
        return 2
    return None


def scan(text: str, created: date) -> Scan:
    """Every day the text names, and whether it names a past day or an invalid date.

    Each word is tried in this order, and the first match wins: a fixed pair, 'ngày N', 'thứ N', a fixed word, then
    the words whose meaning comes from context. A word read with the one before it is not read again."""
    s = Scan()
    for m in _DM.finditer(text):  # D/M and D/M/YYYY first, day before month
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        s.add(day_month(created, d, mo, int(y) if y else None))
    toks = _tokens(_DM.sub(" ", text))
    i = 0
    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        step = 1
        if nxt is not None and (t.text, nxt.text) in FIXED_PAIRS:
            day = FIXED_PAIRS[t.text, nxt.text]
            if day is None:
                s.past = True
            else:
                s.add(day(created))
            step = 2
        elif t.is_("ngày") and nxt is not None and nxt.text.isdigit() and 1 <= int(nxt.text) <= 31:
            s.add(day_of_month(created, int(nxt.text)))
            step = 2
        elif t.is_("thứ") and nxt is not None and nxt.text in WEEKDAYS:
            s.add(next_weekday(created, WEEKDAYS[nxt.text]))
            step = 2
        elif t.text in FIXED_WORDS:
            s.add(FIXED_WORDS[t.text](created))
        elif (days := _days_by_context(toks, i)) is not None:
            s.add(plus_days(created, days))
        i += step
    return s


@dataclass(frozen=True)
class Resolution:
    date: date | None  # None: the message names no day (the caller uses the created date)
    reason: str | None  # set when the message is not an order because of its day words


def resolve(text: str, created: date, max_days_ahead: int) -> Resolution:
    s = scan(text, created)
    if s.past:
        return Resolution(None, PAST_DAY)
    if s.invalid:
        return Resolution(None, INVALID_DATE)
    if len(s.dates) > 1:
        return Resolution(None, SEVERAL_DATES)
    if not s.dates:
        return Resolution(None, None)
    d = s.dates[0]
    if reason := check_range(d, created, max_days_ahead):
        return Resolution(None, reason)
    return Resolution(d, None)

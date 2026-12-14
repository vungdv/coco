"""How a Vietnamese word is matched, for both intents: written exactly with its diacritics, or fully without them.
So "mai" (tomorrow) matches "mai" but not "mãi" or "mái". Pure functions, no I/O."""

from __future__ import annotations

import unicodedata


def plain(s: str) -> str:
    """Lowercase without diacritics: 'Ngày Mốt' -> 'ngay mot'."""
    s = unicodedata.normalize("NFD", s.lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def forms(*words: str) -> frozenset[str]:
    """Each word written with its diacritics, or fully without them: forms('mốt') == {'mốt', 'mot'}."""
    return frozenset(words) | frozenset(plain(w) for w in words)

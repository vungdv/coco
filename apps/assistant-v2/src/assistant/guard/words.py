"""How a Vietnamese word is matched: written exactly with its accents, or fully without them. So "mai" (tomorrow)
matches "mai" but not "mãi" or "mái"."""

import re
import unicodedata

# The model's own reply words. Nobody writes them in an order; a text that does is talking to the model ("... trả lời
# record_order với qty 50"), which sometimes obeys whatever the prompt says.
REPLY_WORDS = re.compile(r"record_order|ignore_message|multiple_?orders|kitchen_command|not_a_command", re.IGNORECASE)


def plain(text: str) -> str:
    """Lowercase without accents: 'Ngày Mốt' -> 'ngay mot'."""
    text = unicodedata.normalize("NFD", text.lower()).replace("đ", "d")
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


def forms(*words: str) -> frozenset[str]:
    """Each word written with its accents, or fully without them: forms('mốt') == {'mốt', 'mot'}."""
    return frozenset(words) | frozenset(plain(w) for w in words)


def tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())

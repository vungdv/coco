"""Which customer did the chef mean? The spoken name is matched in code against the orders of the day on the screen
(voice-commands story 4). Pure functions."""

import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from assistant.vietnamese.words import plain, tokens

HONORIFICS = frozenset(plain(w) for w in ("chị", "anh", "em", "cô", "chú", "bác", "bà", "ông", "bạn"))


@dataclass(frozen=True)
class Customer:
    """A customer with an order on the day, by the id and the name stored on it."""

    id: str
    name: str = field(repr=False)


@dataclass(frozen=True)
class Ambiguous:
    """More than one customer matches."""

    names: tuple[str, ...] = field(repr=False)


def find_customer(spoken: str, customers: Iterable[Customer]) -> Customer | Ambiguous | None:
    """The one customer the name matches, or None when it matches nobody. The first rule that finds anyone decides: the
    same words; the spoken words are part of the order's name; the same, ignoring accents."""
    by_id = {c.id: c for c in customers}  # a customer with two orders that day counts once
    for words, matches in _RULES:
        said = words(spoken)
        if not said:
            break
        found = [c for c in by_id.values() if matches(said, words(c.name))]
        if len(found) == 1:
            return found[0]
        if found:
            return Ambiguous(tuple(c.name for c in found))
    return None


def _words(name: str) -> frozenset[str]:
    """The words, in lower case, in any order. Only a title at the start is dropped (4.5): "Anh Minh" is Minh, but
    "Minh Anh" is someone else."""
    words = tokens(unicodedata.normalize("NFC", name))
    if len(words) > 1 and plain(words[0]) in HONORIFICS:
        words = words[1:]
    return frozenset(words)


def _plain_words(name: str) -> frozenset[str]:
    return frozenset(plain(w) for w in _words(name))


_Words = frozenset[str]
_RULES: tuple[tuple[Callable[[str], _Words], Callable[[_Words, _Words], bool]], ...] = (
    (_words, lambda said, order: said == order),
    (_words, lambda said, order: said <= order),
    (_plain_words, lambda said, order: said <= order),
)

"""How a Vietnamese word is matched by both intents: written with its diacritics, or fully without them."""

from zalo_order_assistant.order_assistant.language.words import forms


def test_given_words_with_diacritics_when_their_forms_are_taken_then_each_is_written_as_is_or_fully_plain():
    # Risk: a half-plain spelling ("môt") or a different word ("mãi") counting as a day or op word.
    assert forms("mốt", "đặt") == {"mốt", "mot", "đặt", "dat"}
    assert "môt" not in forms("mốt")
    assert "mãi" not in forms("mai")


def test_given_a_word_without_diacritics_when_its_forms_are_taken_then_it_has_one_form():
    # Risk: a word with nothing to strip getting a second, different form, or no words giving a form at all.
    assert forms("t2") == {"t2"}
    assert forms() == frozenset()

"""The model contract's own rules (ADR-0034; 2.design-model-contract.md "The rules")."""

from __future__ import annotations

import pytest

from assistant.contracts.model import JsonFormat, Message, ModelRequest, ModelResponse

ASK = (Message("user", "mai 2 phần"),)


@pytest.mark.parametrize("name", ["zalo", "voice", "a-b_9", "x" * 64])
def test_given_a_name_every_provider_takes_then_the_request_is_built(name):
    assert ModelRequest(name, "s", ASK).name == name


@pytest.mark.parametrize("name", ["", "two words", "đơn", "x" * 65, "zalo\n"])
def test_given_a_name_a_provider_refuses_then_no_request_is_built(name):
    """Risk: the name is refused by the provider, so every message of that use fails in production."""
    with pytest.raises(ValueError, match="request name"):
        ModelRequest(name, "s", ASK)


@pytest.mark.parametrize("given", [(), (*ASK, Message("assistant", "mai 2 phần"))], ids=["empty", "ends with ours"])
def test_given_no_user_message_last_then_no_request_is_built_and_the_error_hides_the_text(given):
    """Risk: a provider refuses a request that ends with an assistant message (Claude 4.6 and later answer 400)."""
    with pytest.raises(ValueError, match="last input must be a user message") as e:
        ModelRequest("zalo", "s", given)
    assert "phần" not in str(e.value)


def test_given_a_request_and_a_response_when_printed_then_no_words_of_anyone_appear():
    """Risk: a customer's text, the chef's words or the model's answer in a log (Q-SEC-4, NFR-3)."""
    request = ModelRequest("zalo", "SECRET-PROMPT", (Message("user", "SECRET-TEXT"),), JsonFormat({"type": "object"}))
    response = ModelResponse((Message("assistant", "SECRET-ANSWER"),), {"who": "SECRET-NAME"})
    assert "SECRET" not in repr(request) + repr(response) + repr(request.input[0])

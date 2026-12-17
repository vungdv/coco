from dataclasses import FrozenInstanceError
from datetime import datetime

import pytest

from assistant import ports
from assistant.events import VN_TZ, FailureKind, Message, Order, PipelineState, PublishFailed


def test_message_text_is_never_in_repr():
    m = Message("g1/1", "Shop", "Mai", False, "secret text", datetime(2026, 11, 23, 9, tzinfo=VN_TZ))
    o = Order("g1/1", "Mai", 2, "2026-11-24", "secret text", datetime(2026, 11, 23, 9, tzinfo=VN_TZ))
    assert "secret text" not in repr(m) and "secret text" not in repr(o)


def test_events_are_immutable():
    e = PublishFailed("k", FailureKind.SYSTEMIC, 401)
    with pytest.raises(FrozenInstanceError):
        e.status = 200  # type: ignore[misc]


def test_ports_expose_the_protocols_the_parts_are_wired_by():
    """The audit log is gone: the intake queue's closed events are the record (order-intake 2.design.md)."""
    assert {"MessageSource", "LinePublisher", "Mediator"} <= set(dir(ports))
    assert "AuditLog" not in dir(ports)


def test_given_an_order_when_stored_as_a_line_then_the_same_order_comes_back():
    """Risk: a retry re-sends a different line than the first attempt, and the ledger answers a conflict."""
    from assistant.events import Op
    from assistant.order_line import order_from_line, order_to_line

    o = Order(
        "g1/1", "Mai", None, "2026-11-24", "hủy nhé", datetime(2026, 11, 23, 9, tzinfo=VN_TZ), "zalo:42", Op.CANCEL
    )
    assert order_from_line(order_to_line(o)) == o and order_from_line(order_to_line(o)).message == "hủy nhé"


def test_given_a_note_that_opens_the_order_when_stored_then_the_retry_sends_it_again_with_the_flag():
    """Risk: a retry of an unclear note (spec preorder 2.6) drops the flag, and the ledger answers no_open_order."""
    from assistant.events import Op
    from assistant.order_line import order_from_line, order_to_line

    sent = datetime(2026, 11, 23, 9, tzinfo=VN_TZ)
    o = Order("g1/1", "Mai", None, "2026-11-23", "ok", sent, op=Op.NOTE, opens_order=True)
    assert order_from_line(order_to_line(o)) == o


def test_given_a_change_with_a_fallback_when_stored_then_the_retry_asks_for_it_again():
    """Risk: a retry drops the fallback, so the message is not applied, or conflicts with the note already stored."""
    from assistant.events import Op
    from assistant.order_line import order_from_line, order_to_line

    sent = datetime(2026, 11, 23, 9, tzinfo=VN_TZ)
    o = Order("g1/1", "Mai", None, "2026-11-23", "hủy", sent, op=Op.CANCEL, on_no_open_order=Op.NOTE)
    assert order_from_line(order_to_line(o)) == o


def test_given_a_line_stored_before_opens_order_existed_when_read_then_it_does_not_open():
    """Risk: a line checkpointed by the previous version cannot be read after the upgrade, so its message is stuck."""
    from assistant.order_line import order_from_line, order_to_line

    line = order_to_line(Order("g1/1", "Mai", 2, "2026-11-23", "2 phần", datetime(2026, 11, 23, 9, tzinfo=VN_TZ)))
    del line["opens_order"]
    assert order_from_line(line).opens_order is False


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (401, PipelineState.PUBLISHER_UNAUTHORIZED),
        (403, PipelineState.PUBLISHER_UNAUTHORIZED),
        (None, PipelineState.PUBLISHER_UNAVAILABLE),  # no answer: a network error
        (404, PipelineState.PUBLISHER_UNAVAILABLE),
        (503, PipelineState.PUBLISHER_UNAVAILABLE),
    ],
)
def test_given_a_refused_send_when_its_state_is_taken_then_only_401_and_403_say_the_key_is_wrong(status, state):
    """Risk: the status line tells the owner to fix the API key when the API is only down, or to wait when the key
    was revoked (preorder 8.1, voice-commands "Configuration")."""
    assert PipelineState.for_publisher(status) is state

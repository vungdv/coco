from dataclasses import FrozenInstanceError
from datetime import datetime

import pytest

from zalo_order_assistant import ports
from zalo_order_assistant.events import VN_TZ, FailureKind, Message, Order, PipelineState, PublishFailed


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
    from zalo_order_assistant.events import Op
    from zalo_order_assistant.order_line import order_from_line, order_to_line

    o = Order(
        "g1/1", "Mai", None, "2026-11-24", "hủy nhé", datetime(2026, 11, 23, 9, tzinfo=VN_TZ), "zalo:42", Op.CANCEL
    )
    assert order_from_line(order_to_line(o)) == o and order_from_line(order_to_line(o)).message == "hủy nhé"


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (401, PipelineState.PUBLISHER_UNAUTHORIZED),
        (403, PipelineState.PUBLISHER_UNAUTHORIZED),
        (None, PipelineState.PUBLISHER_UNAVAILABLE),  # no answer: a network error
        (400, PipelineState.PUBLISHER_UNAVAILABLE),
        (404, PipelineState.PUBLISHER_UNAVAILABLE),
        (408, PipelineState.PUBLISHER_UNAVAILABLE),
        (429, PipelineState.PUBLISHER_UNAVAILABLE),
        (500, PipelineState.PUBLISHER_UNAVAILABLE),
        (503, PipelineState.PUBLISHER_UNAVAILABLE),
    ],
)
def test_given_a_refused_send_when_its_state_is_taken_then_only_401_and_403_say_the_key_is_wrong(status, state):
    """Risk: the status line tells the owner to fix the API key when the API is only down, or to wait when the key
    was revoked (zalo-intake 8.1, voice-commands "Configuration")."""
    assert PipelineState.for_publisher(status) is state

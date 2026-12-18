"""A spoken command sent from the board arrives as an event the database made (`send_voice_command`, ADR-0026). The
Assistant reads it with the same contract as a command its voice channel claimed, and answers on the queue the event
names."""

from __future__ import annotations

from datetime import UTC, datetime

from assistant.contracts.voice_command import COMMAND_V1, to_command
from assistant.intake_queue import CloudEvent

# What `send_voice_command` stores, and the Event Queue API hands out (supabase/tests/voice_command_queue.sql).
FROM_THE_BOARD = {
    "specversion": "1.0",
    "id": "8f7f4535-06cf-4917-aeea-355ce3086e50",
    "source": "/channels/voice",
    "type": "intake.voice.command.v1",
    "datacontenttype": "application/json",
    "time": "2030-12-01T03:00:00.123456Z",
    "traceparent": "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01",
    "replyto": "replies.voice.b58d54b9-1fdf-4b29-aef8-2c8eb1234857",
    "data": {
        "transcript": "Hương thêm 2",
        "delivery_date": "2030-12-01",
        "deadline": 1906000105.5,
        "orders": [{"customer_id": "hương", "customer_name": "Hương", "quantity": 3, "delivered": False}],
    },
}


def test_given_a_command_sent_from_the_board_then_the_voice_contract_reads_it_whole():
    """Risk: the database and the Assistant drift apart, so every spoken command is refused as not a voice command."""
    event = CloudEvent.from_dict(FROM_THE_BOARD)
    command, deadline = to_command(event)
    assert event.type == COMMAND_V1 and event.replyto == "replies.voice.b58d54b9-1fdf-4b29-aef8-2c8eb1234857"
    assert (command.id, command.transcript, command.delivery_date) == (event.id, "Hương thêm 2", "2030-12-01")
    assert command.created_at == datetime(2030, 12, 1, 3, 0, 0, 123456, tzinfo=UTC)
    assert [(o.customer_name, o.quantity, o.delivered) for o in command.orders] == [("Hương", 3, False)]
    assert deadline == 1906000105.5

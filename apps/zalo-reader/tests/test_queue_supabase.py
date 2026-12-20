"""The reader's publish against the real Event Queue API (`pytest -m supabase`)."""

from __future__ import annotations

import pytest
import requests

from zalo_reader.events import ReaderState, ReaderStatus
from zalo_reader.ports import QueueUnavailable
from zalo_reader.queue import SupabaseQueuePublisher
from zalo_reader.trace_context import new_traceparent
from zalo_reader.wire import READER_STATE, state_event

pytestmark = pytest.mark.supabase


def test_given_a_valid_state_when_published_then_the_queue_holds_it(local_supabase):
    """Risk: the reader's request shape drifts from the Event Queue API, and nothing reaches the queue."""
    q = SupabaseQueuePublisher(local_supabase.url, local_supabase.api_key)
    q.publish(READER_STATE, state_event(ReaderState(ReaderStatus.READY), new_traceparent()))
    depth = requests.get(
        f"{local_supabase.url}/functions/v1/event-queue/depth",
        params={"queue": READER_STATE},
        headers={"x-api-key": local_supabase.api_key},
        timeout=10,
    ).json()["depth"]
    assert depth >= 1


def test_given_a_wrong_key_then_the_publish_is_unavailable(local_supabase):
    q = SupabaseQueuePublisher(local_supabase.url, "wrong-key")
    with pytest.raises(QueueUnavailable):
        q.publish(READER_STATE, state_event(ReaderState(ReaderStatus.READY), new_traceparent()))

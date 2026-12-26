import httpx2
import pytest

from assistant.adapters.event_queue import EventQueueClient, QueueError
from assistant.event import CloudEvent
from assistant.failures import Unavailable
from tests.fake_event_queue import API_KEY, SUPABASE_URL, FakeEventQueueApi

EVENT = {
    "specversion": "1.0",
    "id": "e1",
    "source": "/channels/zalo/g1",
    "type": "intake.zalo.message.v1",
    "time": "2026-12-21T02:30:00+00:00",  # the queue gives `time` back in UTC
    "data": {"text": "mai cho chị 2 phần"},
}


def queue_of(api: FakeEventQueueApi, key: str = API_KEY) -> EventQueueClient:
    return EventQueueClient(f"{SUPABASE_URL}/", key, http=api.client())


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_consume_takes_the_waiting_event_with_its_lease() -> None:
    """Given an event waiting in a queue, when it is consumed, then it comes back whole with the seq and lease the API
    gave, and the call carries the restaurant's key: protects the turn from reading a changed event, and `ack` from
    having nothing to give back."""
    api = FakeEventQueueApi()
    api.publish("inbox.zalo", EVENT)

    delivery = queue_of(api).consume(["inbox.zalo"])

    assert delivery is not None
    assert delivery.event == CloudEvent.model_validate(EVENT)
    assert (delivery.seq, delivery.lease) == (1, api.queues["inbox.zalo"][0]["lease"])
    assert str(api.requests[0].url) == f"{SUPABASE_URL}/functions/v1/event-queue/consume"
    assert api.requests[0].headers["x-api-key"] == API_KEY


def test_ack_removes_the_event() -> None:
    """Given a consumed event, when it is acked, then the queue no longer holds it: protects against handling the
    same message twice in the next run."""
    api = FakeEventQueueApi()
    api.publish("inbox.zalo", EVENT)
    queue = queue_of(api)

    delivery = queue.consume(["inbox.zalo"])
    assert delivery is not None
    queue.ack(delivery)

    assert api.queues["inbox.zalo"] == []
    assert queue.consume(["inbox.zalo"]) is None


def test_a_released_event_is_ready_again_in_its_place() -> None:
    """Given two events and the first one consumed, when it is released, then the next consume gives it again, before
    the second: protects a customer's messages from changing places after a failure."""
    api = FakeEventQueueApi()
    api.publish("inbox.zalo", EVENT)
    api.publish("inbox.zalo", EVENT | {"id": "e2"})
    queue = queue_of(api)
    delivery = queue.consume(["inbox.zalo"])
    assert delivery is not None

    queue.release(delivery)

    again = queue.consume(["inbox.zalo"])
    assert again is not None and again.event.id == "e1"
    assert api.requests[1].url.path == "/functions/v1/event-queue/nack"


def test_queues_are_asked_in_the_order_given() -> None:
    """Given an event in each of two queues, when they are consumed, then the queue named first is served first and the
    names go to the API in that order: protects a spoken command from waiting behind a backlog of Zalo messages."""
    api = FakeEventQueueApi()
    api.publish("inbox.zalo", EVENT)
    api.publish("inbox.voice", EVENT | {"id": "v1", "type": "intake.voice.command.v1"})

    delivery = queue_of(api).consume(["inbox.voice", "inbox.zalo"])

    assert delivery is not None and delivery.event.id == "v1"
    assert api.requests[0].read() == b'{"queues":["inbox.voice","inbox.zalo"]}'


def test_a_published_event_waits_in_its_queue_as_it_was_given() -> None:
    """Given an event, when it is published to a queue, then the call carries the restaurant's key, and the event waits
    there with its attributes and data, and no attribute it does not have: protects the board from an answer it cannot
    read, and the envelope from a null, which the contract refuses."""
    api = FakeEventQueueApi()

    queue_of(api).publish("replies.voice.u1", CloudEvent.model_validate(EVENT))

    [row] = api.queues["replies.voice.u1"]
    assert CloudEvent.model_validate(row["event"]) == CloudEvent.model_validate(EVENT)
    assert None not in row["event"].values()
    assert str(api.requests[0].url) == f"{SUPABASE_URL}/functions/v1/event-queue/publish"
    assert api.requests[0].headers["x-api-key"] == API_KEY


# --- edge cases -------------------------------------------------------------------------------------------------------


def test_an_empty_queue_gives_nothing() -> None:
    """Given no event waiting, when the queue is consumed, then it gives None: protects the command's loop, which stops
    on it."""
    assert queue_of(FakeEventQueueApi()).consume(["inbox.voice", "inbox.zalo"]) is None


# --- error conditions -------------------------------------------------------------------------------------------------


def test_a_refused_key_is_an_error_that_names_only_the_status() -> None:
    """Given a key the API refuses, when the queue is consumed, then it raises with the status and nothing else:
    protects against a run that reads a refusal as an empty queue, and against a log that quotes the key."""
    with pytest.raises(Unavailable, match=r"^event queue consume: HTTP 401$"):
        queue_of(FakeEventQueueApi(), key="wrong-key").consume(["inbox.zalo"])


def test_an_ack_under_a_lease_no_longer_held_is_an_error() -> None:
    """Given an event that was handed out again under a new lease, when the first holder acks it, then it raises:
    protects against believing an event was removed while another consumer still holds it."""
    api = FakeEventQueueApi()
    api.publish("inbox.zalo", EVENT)
    queue = queue_of(api)
    delivery = queue.consume(["inbox.zalo"])
    assert delivery is not None
    api.queues["inbox.zalo"][0]["lease"] = "00000000-0000-4000-8000-000000000000"  # the lease ran out; another took it

    with pytest.raises(QueueError, match=r"HTTP 409"):
        queue.ack(delivery)
    assert len(api.queues["inbox.zalo"]) == 1


def test_an_event_that_is_not_stored_is_an_error() -> None:
    """Given a key the API refuses, when an event is published, then it raises with the status only: protects against a
    command that is acked although the chef never got its answer."""
    with pytest.raises(Unavailable, match=r"^event queue publish: HTTP 401$"):
        queue_of(FakeEventQueueApi(), key="wrong-key").publish("replies.voice.u1", CloudEvent.model_validate(EVENT))


@pytest.mark.parametrize("status", [401, 403, 429, 500, 502, 503, 504])
def test_a_queue_that_is_down_is_unavailable(status: int) -> None:
    """Given a queue that is down, rate limits or refuses the key, when it is asked for an event, then it is
    Unavailable: protects the worker from taking an outage for a fault of the event."""
    http = httpx2.Client(transport=httpx2.MockTransport(lambda request: httpx2.Response(status)))

    with pytest.raises(Unavailable, match=rf"^event queue consume: HTTP {status}$"):
        EventQueueClient(SUPABASE_URL, API_KEY, http=http).consume(["inbox.zalo"])


@pytest.mark.parametrize("error", [httpx2.ConnectError, httpx2.ReadError, httpx2.ReadTimeout])
def test_a_queue_that_gives_no_answer_is_unavailable(error: type[httpx2.TransportError]) -> None:
    """Given a connection that is refused, dropped or too slow, when the queue is asked, then it is Unavailable, with
    the kind of error only: protects against a run that knows the HTTP library's errors, and a log that quotes them."""

    def fail(request: httpx2.Request) -> httpx2.Response:
        raise error("secret detail")

    http = httpx2.Client(transport=httpx2.MockTransport(fail))

    with pytest.raises(Unavailable, match=rf"^event queue consume: {error.__name__}$"):
        EventQueueClient(SUPABASE_URL, API_KEY, http=http).consume(["inbox.zalo"])


# --- the check of assistant.dependencies ------------------------------------------------------------------------------


def test_the_check_passes_and_takes_no_event() -> None:
    """Given an event waiting, when the queue is checked, then it passes and the event is still ready: protects an
    event from being held by a check for the length of a lease."""
    api = FakeEventQueueApi()
    api.publish("inbox.zalo", EVENT)

    queue_of(api).check()

    assert [(r.method, r.url.path) for r in api.requests] == [("GET", "/functions/v1/event-queue/depth")]
    assert api.queues["inbox.zalo"][0]["lease"] is None


def test_the_check_of_a_queue_that_refuses_the_key_says_so() -> None:
    """Given a revoked key, when the queue is checked, then the reason names the status: protects the owner from
    looking for an outage when the key is wrong."""
    with pytest.raises(Unavailable, match="^event queue depth: HTTP 401$") as raised:
        queue_of(FakeEventQueueApi(), key="revoked").check()

    assert raised.value.error_type == "event_queue.http_401"


@pytest.mark.parametrize("body", [b"<html>Wi-Fi login</html>", b"{}", b"[]"])
def test_the_check_does_not_take_another_servers_answer_for_the_queues(body: bytes) -> None:
    """Given a login page of a Wi-Fi network that answers 200, when the queue is checked, then it fails: protects
    against a start that says all is well when nothing reaches Supabase."""
    http = httpx2.Client(transport=httpx2.MockTransport(lambda request: httpx2.Response(200, content=body)))

    with pytest.raises(QueueError, match="an answer that is not a depth"):
        EventQueueClient(SUPABASE_URL, API_KEY, http=http).check()

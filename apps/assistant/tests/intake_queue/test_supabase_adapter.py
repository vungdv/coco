"""The Supabase queue adapter on its own (ADR-0026): how it speaks to the Event Queue API, and how it fails. The shared
rules of a queue are in test_queue_contract.py, which also runs the adapter against a local Supabase.

Each test names the situation and the risk it protects against. The HTTP session is the one outside boundary, so it is
the only thing faked here.
"""

from __future__ import annotations

import threading
import time

import pytest
import requests

from assistant.intake_queue import CloudEvent, QueueUnavailable, StateError, SupabaseEventQueue

URL = "https://x.supabase.co"
LEASE = "11111111-2222-3333-4444-555555555555"
WIRE = {"specversion": "1.0", "id": "m1", "source": "/s", "type": "t.v1", "data": {"text": "hi"}}


class Resp:
    def __init__(self, status: int, body: object = None) -> None:
        self.status_code, self._body = status, body

    def json(self) -> object:
        return self._body


class Session:
    """Answers each call from a script, and keeps what was sent."""

    def __init__(self, *answers: Resp | Exception) -> None:
        self.answers, self.calls = list(answers), []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def close(self) -> None:
        pass


def queue(*answers, **kw) -> tuple[SupabaseEventQueue, Session]:
    s = Session(*answers)
    return SupabaseEventQueue(URL, "secret-key", session=s, poll_interval=0.01, **kw), s


def taken(seq: int = 7) -> Resp:
    return Resp(200, {"seq": seq, "lease": LEASE, "event": WIRE})


def test_given_an_event_when_published_then_the_api_gets_the_queue_and_the_event_with_the_key():
    """Risk: the event is sent changed, or to the wrong function, or without the key that names the restaurant."""
    q, s = queue(Resp(201))
    q.publish("inbox.zalo", CloudEvent.from_dict(WIRE))
    method, url, kw = s.calls[0]
    assert (method, url) == ("POST", f"{URL}/functions/v1/event-queue/publish")
    assert kw["json"]["queue"] == "inbox.zalo" and kw["json"]["event"]["data"] == {"text": "hi"}
    assert kw["headers"] == {"x-api-key": "secret-key"}


def test_given_a_consumed_event_when_acked_then_the_lease_the_server_gave_is_sent_back():
    """Risk: ack names the wrong event, so another holder's event is removed."""
    q, s = queue(taken(seq=7), Resp(204))
    event = q.consume(["a"])
    q.ack(event)
    assert s.calls[1][2]["json"] == {"seq": 7, "lease": LEASE}


def test_given_a_nack_then_requeue_is_sent_as_asked():
    q, s = queue(taken(), Resp(204), taken(), Resp(204))
    q.nack(q.consume(["a"]))
    q.nack(q.consume(["a"]), requeue=False)
    assert [c[2]["json"]["requeue"] for c in s.calls if "requeue" in c[2]["json"]] == [True, False]


def test_given_a_lease_the_server_no_longer_knows_when_acked_then_state_error():
    """Risk: a holder whose lease ran out acks the event another holder now has."""
    q, _ = queue(taken(), Resp(409))
    with pytest.raises(StateError):
        q.ack(q.consume(["a"]))


def test_given_an_event_not_from_this_object_then_state_error_without_a_call():
    q, s = queue()
    with pytest.raises(StateError):
        q.ack(CloudEvent.from_dict(WIRE))
    assert s.calls == []


def test_given_an_idle_queue_when_waiting_then_it_asks_again_until_an_event_comes():
    """Risk: a wait of a few seconds delays a spoken command by all of it, or never asks again."""
    q, s = queue(Resp(204), Resp(204), taken())
    assert q.consume(["a"], wait=5).id == "m1"
    assert len(s.calls) == 3


def test_given_no_wait_when_idle_then_it_asks_once():
    q, s = queue(Resp(204))
    assert q.consume(["a"]) is None and len(s.calls) == 1


def test_given_no_queues_then_nothing_is_asked():
    q, s = queue()
    assert q.consume([]) is None and s.calls == []


def test_given_a_waiting_consume_when_the_queue_shuts_down_then_it_returns_at_once():
    """Risk: a stop waits for the rest of a long poll."""
    q, _ = queue(*[Resp(204)] * 1000)
    q._poll = 30
    out = []
    t = threading.Thread(target=lambda: out.append(q.consume(["a"], wait=60)))
    t.start()
    time.sleep(0.05)
    q.shutdown()
    t.join(2)
    assert not t.is_alive() and out == [None]


@pytest.mark.parametrize("status", [401, 403, 404, 429, 500, 503])
def test_given_the_api_cannot_serve_us_then_the_queue_is_unavailable(status):
    """Risk: a bad key or an outage is taken for an empty queue, so the Assistant idles and nobody is told."""
    q, _ = queue(Resp(status))
    with pytest.raises(QueueUnavailable):
        q.consume(["a"])


def test_given_a_network_error_then_the_queue_is_unavailable_and_the_key_is_not_in_the_message():
    q, _ = queue(requests.ConnectionError("https://x?key=secret-key"))
    with pytest.raises(QueueUnavailable) as e:
        q.publish("a", CloudEvent.from_dict(WIRE))
    assert "secret-key" not in str(e.value)


def test_given_a_pooled_connection_the_server_closed_when_consuming_then_it_asks_again(monkeypatch):
    """Risk: one dropped idle connection (RemoteDisconnected) ends the whole Assistant."""
    monkeypatch.setattr("assistant.intake_queue._supabase.CONNECTION_RETRY_SECONDS", 0)
    q, s = queue(requests.ConnectionError("closed"), requests.ConnectionError("closed"), taken())
    assert q.consume(["a"]) is not None and len(s.calls) == 3


def test_given_a_read_timeout_when_consuming_then_it_asks_again(monkeypatch):
    """Risk: one slow Edge Function answer (read timeout) ends the whole Assistant."""
    monkeypatch.setattr("assistant.intake_queue._supabase.CONNECTION_RETRY_SECONDS", 0)
    q, s = queue(requests.ReadTimeout("slow"), taken())
    assert q.consume(["a"]) is not None and len(s.calls) == 2


def test_given_a_connection_that_stays_broken_when_consuming_then_the_queue_is_unavailable(monkeypatch):
    monkeypatch.setattr("assistant.intake_queue._supabase.CONNECTION_RETRY_SECONDS", 0)
    q, s = queue(*[requests.ConnectionError("closed")] * 3)
    with pytest.raises(QueueUnavailable):
        q.consume(["a"])
    assert len(s.calls) == 3


def test_given_a_publish_whose_connection_broke_then_it_is_not_asked_again():
    """Risk: a publish that did arrive is sent twice."""
    q, s = queue(requests.ConnectionError("closed"), Resp(201))
    with pytest.raises(QueueUnavailable):
        q.publish("a", CloudEvent.from_dict(WIRE))
    assert len(s.calls) == 1


def test_given_a_request_the_api_refuses_then_value_error_and_not_unavailable():
    """Risk: a bad event is retried for ever as if the service were down."""
    q, _ = queue(Resp(422))
    with pytest.raises(ValueError):
        q.publish("a", CloudEvent.from_dict(WIRE))


def test_given_an_ack_that_got_no_answer_then_the_event_is_still_held_so_the_ack_can_be_tried_again():
    """Risk: the event is forgotten with its result unknown, so it stays on the server until its lease runs out."""
    q, s = queue(taken(), requests.ConnectionError("x"), Resp(204))
    event = q.consume(["a"])
    with pytest.raises(QueueUnavailable):
        q.ack(event)
    q.ack(event)
    assert len(s.calls) == 3


def test_given_a_depth_ask_then_the_count_is_returned():
    q, s = queue(Resp(200, {"depth": 4}))
    assert q.depth("inbox.zalo") == 4 and s.calls[0][2]["params"] == {"queue": "inbox.zalo"}

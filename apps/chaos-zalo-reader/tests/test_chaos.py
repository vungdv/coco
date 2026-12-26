"""The chaos against a queue in memory."""

import pytest

from chaos_zalo_reader.queue import QueueClient, Taken
from chaos_zalo_reader.run import NotClean, Runner
from chaos_zalo_reader.scenarios import MARK, OTHER_CHAT, SCENARIOS, Scenario, cannot_order, event, put


class FakeQueue:
    """An inbox and an Assistant that handles one event a second, but never gets past an id in `poison`."""

    def __init__(self, *, status=201, real=(), poison=()):
        self.now, self.status, self.inbox, self.poison = 0.0, status, list(real), set(poison)

    def sleep(self, seconds):
        self.now += seconds
        if self.inbox and self.inbox[0] not in self.poison:
            self.inbox.pop(0)

    def publish(self, body):
        if self.status == 201 or body["event"]["id"] != "chaos-bad":
            self.inbox.append(body["event"]["id"])
            return 201
        return self.status

    def depth(self):
        return len(self.inbox)

    def take(self):
        return Taken(1, "lease", self.inbox[0]) if self.inbox else None

    def remove(self, taken):
        assert MARK in taken.id, "removed a real message"
        self.inbox.pop(0)

    def give_back(self, taken):
        pass


BAD = Scenario("bad", "", lambda: iter([put(event(id="chaos-bad"))]))


def runner(queue):
    return Runner(queue, 10, clock=lambda: queue.now, sleep=queue.sleep)


def test_given_an_inbox_that_empties_then_the_pipeline_survived():
    assert runner(FakeQueue()).run(BAD).broken is None


def test_given_a_message_that_blocks_the_queue_then_it_is_removed_and_real_messages_stay():
    """Risk: on the real queue, orders wait forever behind a message of the chaos, or are removed with it."""
    queue = FakeQueue(real=["g1/1"], poison=["chaos-bad", "g1/2"])
    queue.inbox.append("chaos-bad")
    queue.inbox.append("g1/3")
    result = runner(queue).run(BAD)
    assert "QUEUE STUCK" in result.broken
    assert not queue.inbox


def test_given_a_real_message_that_blocks_the_queue_then_it_is_never_removed():
    queue = FakeQueue(real=["g1/1"], poison=["g1/1"])
    with pytest.raises(NotClean):
        runner(queue).run(BAD)
    assert queue.inbox[0] == "g1/1"


def test_given_a_long_queue_that_gets_shorter_then_it_is_not_stuck():
    assert runner(FakeQueue(real=[f"g1/{n}" for n in range(50)])).run(BAD).broken is None


def test_given_a_5xx_then_the_reader_would_be_stuck():
    assert "READER STUCK" in runner(FakeQueue(status=500)).run(BAD).broken


def test_given_a_refused_message_then_nothing_broke():
    assert runner(FakeQueue(status=422)).run(BAD).broken is None


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_no_scenario_can_become_an_order_and_each_message_can_be_found_again(scenario):
    """Risk: the chaos puts a false order in the real order book, or leaves messages nobody can tell from real ones."""
    bodies = list(scenario.bodies())
    assert bodies
    for body in bodies:
        assert cannot_order(body)
        if isinstance(body, dict) and isinstance(body["event"], dict) and isinstance(body["event"].get("id"), str):
            assert MARK in body["event"]["id"]


@pytest.mark.parametrize(
    "body",
    [
        put(event(data={"text": "2 phần", "sender": "An", "chat": {"kind": "private"}})),
        put(event(data={"text": "2 phần", "sender": "An", "chat": OTHER_CHAT | {"name": "Cơm Phương Bắc"}})),
        put(event(type="intake.voice.command.v1", data={"transcript": "An 2 suất"})),
        b'{"type": "intake.zalo.message.v1"}',
    ],
)
def test_given_a_message_that_could_be_an_order_then_it_is_not_sent(body, monkeypatch):
    queue = QueueClient("http://127.0.0.1:1", "key")
    monkeypatch.setattr(queue._http, "post", lambda *_, **__: pytest.fail("sent"))
    with pytest.raises(ValueError, match="not sent"):
        queue.publish(body)

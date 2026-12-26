"""How a scenario is judged, against a pipeline in memory."""

import json

import pytest

from chaos_zalo_reader import local
from chaos_zalo_reader.run import run
from chaos_zalo_reader.scenarios import SCENARIOS, Scenario, order_event, put


class FakePipeline:
    """Answers `status` to the first message, and never handles anything once `stuck`."""

    def __init__(self, *, status=201, stuck=False, normal=2, hostile=2):
        self.sent, self.queue, self.emptied = [], 0, False
        self.status, self.stuck, self.orders = status, stuck, (hostile, normal)

    def publish(self, body):
        status = 201 if self.sent else self.status
        self.sent.append(body)
        self.queue += status == 201
        return status

    def waiting(self):
        if not self.stuck:
            self.queue = max(0, self.queue - 1)
        return self.queue

    def empty(self):
        self.queue, self.emptied = 0, True

    def portions(self, customer):
        return self.orders[customer == self.sent[-1]["event"]["subject"].removeprefix("zalo:")]


ONE = Scenario("one", "", lambda c: iter([put(order_event(c))]), portions=2)


def judge(pipeline):
    now = [0.0]
    return run(ONE, pipeline, 10, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))


def test_given_the_normal_order_after_it_is_saved_then_the_pipeline_survived():
    pipeline = FakePipeline()
    assert judge(pipeline).broken is None
    assert len(pipeline.sent) == 2


@pytest.mark.parametrize(
    ("pipeline", "says"),
    [
        (FakePipeline(status=500), "READER STUCK"),
        (FakePipeline(stuck=True), "QUEUE STUCK"),
        (FakePipeline(normal=0), "ORDER LOST"),
        (FakePipeline(hostile=20), "WRONG ORDER"),
    ],
)
def test_given_a_broken_pipeline_then_the_result_says_what_broke(pipeline, says):
    assert says in judge(pipeline).broken


def test_given_a_refused_message_then_that_is_no_break():
    """Risk: the queue doing its job, a 4xx, is reported as a fault."""
    assert judge(FakePipeline(status=422)).broken is None


def test_given_a_stuck_queue_then_it_is_emptied_for_the_next_scenario():
    pipeline = FakePipeline(stuck=True)
    judge(pipeline)
    assert pipeline.emptied


def test_every_scenario_has_its_own_name_and_bodies_that_can_be_sent():
    assert len({s.name for s in SCENARIOS}) == len(SCENARIOS)
    for s in SCENARIOS:
        bodies = list(s.bodies("c"))
        assert bodies
        for body in bodies:
            assert isinstance(body, bytes) or json.dumps(body).encode()


def test_the_chaos_can_only_reach_this_computer(monkeypatch):
    """Risk: a leftover SUPABASE_URL sends hostile messages to the real restaurant."""
    monkeypatch.setenv("SUPABASE_URL", "https://real.example")
    sent = []
    pipeline = local.LocalPipeline()

    class Answer:
        status_code = 201

    monkeypatch.setattr(pipeline._http, "post", lambda url, **_: sent.append(url) or Answer())
    pipeline.publish(b"")
    assert sent == ["http://127.0.0.1:54321/functions/v1/event-queue/publish"]

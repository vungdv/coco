"""Crash and restart of the voice lane on a real SQLite queue file (order-intake slice 2 exit criteria).

A `Board` plays `voice_commands` and the Voice Command API: claim with the 2-minute lease, and a report only while a
command is `processing`. A `Ledger` plays the Order API: one line per `(source, external_id)`, a replay answers the
stored line. An unclean exit is a `Crash` (a BaseException, which the handler does not catch) followed by a new
process on the same file: a new queue, a new channel and Order Assistant, `recover()`. Every test
ends with no command left on "working" and at most one line per command.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest

from assistant.contracts.voice_command import Command, DayOrder
from assistant.events import VN_TZ, OrderPublished
from assistant.intake_queue import open_queue
from assistant.order_assistant.voice.types import Parsed
from assistant.shared.model_adapter import ModelUnavailable
from tests.order_assistant.voice_rig import VoiceRig

CREATED = datetime(2026, 12, 13, 9, 12, tzinfo=VN_TZ)
ORDERS = (DayOrder("zalo:111", "Lê Hương", 7),)
TOTAL = Parsed("Lê Hương", "total", 4)
LEASE = 120.0


class Crash(BaseException):
    """The process dies here: power cut, kill -9."""


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds
        return False


class Board:
    def __init__(self, clock, *ids, crash_on_finish=0):
        self.clock, self.crash_on_finish = clock, crash_on_finish
        self.rows = {i: {"status": "queued", "claimed_at": None, "result": None} for i in ids}

    def claim(self, traceparent):
        for cid, row in self.rows.items():
            stale = row["status"] == "processing" and self.clock() - row["claimed_at"] > LEASE
            if row["status"] == "queued" or stale:
                row.update(status="processing", claimed_at=self.clock())
                return Command(cid, "Lê Hương, 4 suất", "2026-12-13", CREATED, ORDERS)
        return None

    def finish(self, command_id, status, result, traceparent):
        if self.crash_on_finish:
            self.crash_on_finish -= 1
            raise Crash
        row = self.rows[command_id]
        if row["status"] != "processing":
            return False
        row.update(status=status, result=result)
        return True

    def working(self):
        return [cid for cid, row in self.rows.items() if row["status"] in ("queued", "processing")]


class Ledger:
    def __init__(self, clock, crash_after_store=0):
        self.clock, self.crash_after_store, self.lines, self.posts = clock, crash_after_store, {}, 0

    def publish_now(self, order, traceparent=None, *, timeout=None):
        self.posts += 1
        self.lines.setdefault(("voice", order.key), order)
        if self.crash_after_store:
            self.crash_after_store -= 1
            raise Crash  # stored, but the answer never reached the Assistant
        stored = self.lines[("voice", order.key)]
        return OrderPublished(
            order.key,
            {
                "id": "o1",
                "customer_name": stored.who,
                "quantity": stored.qty or 0,
                "line": {"op": stored.op.value, "quantity": stored.qty or 0},
            },
        )


class Model:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def read(self, transcript, timeout=None):
        self.calls += 1
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, BaseException):
            raise a
        return a


class Shop:
    """One Assistant process after another on the same queue file."""

    def __init__(self, tmp_path, board, ledger, max_attempts=5):
        self.path, self.board, self.ledger, self.max_attempts = (
            tmp_path / "data" / "intake.db",
            board,
            ledger,
            max_attempts,
        )
        self.clock = board.clock
        self.queue = None

    def start(self, model, wait=None):
        if self.queue is not None:
            self.queue.shutdown()
        self.queue = open_queue(self.path)
        worker = VoiceRig(
            self.board,
            model,
            self.ledger,
            max_attempts=self.max_attempts,
            wait=wait or self.clock.sleep,
            queue=self.queue,
            clock=self.clock,
        )
        return worker

    def run_until_crash(self, model):
        with pytest.raises(Crash):
            self.start(model).run_once()

    def finish(self):
        self.queue.shutdown()

    def row(self, id_: str, queue: str = "inbox.voice") -> str | None:
        """The stored event's state, "ready" or "inflight", read from the file; None when it was acked."""
        db = sqlite3.connect(self.path)
        try:
            row = db.execute("SELECT inflight FROM event WHERE queue = ? AND id = ?", (queue, id_)).fetchone()
        finally:
            db.close()
        return None if row is None else ("inflight" if row[0] else "ready")


@pytest.fixture
def clock():
    return Clock()


def test_given_a_crash_after_the_post_when_restarted_in_time_then_the_model_is_asked_again_and_it_is_acked_done(
    tmp_path, clock
):
    """Risk: the restart writes a second line, or leaves the chef on "working" (7.1, 7.2). The worker's state is in
    memory, so the model is asked again; the line keeps its key, so the ledger replays it."""
    board, ledger = Board(clock, "c1"), Ledger(clock, crash_after_store=1)
    shop = Shop(tmp_path, board, ledger)
    shop.run_until_crash(Model(TOTAL))
    clock.t += 30
    model = Model(TOTAL)
    shop.start(model).run_once()
    assert model.calls == 1 and ledger.posts == 2 and len(ledger.lines) == 1
    assert board.rows["c1"]["status"] == "done" and board.working() == []
    shop.finish()


@pytest.mark.xfail(
    strict=True,
    reason="the worker's state is in memory (3.task-worker-refactor): after a restart it no longer knows a line was "
    "sent, so the chef reads assistant_error, not result_unknown. Needs a durable worker state.",
)
def test_given_a_crash_after_the_post_when_restarted_after_the_deadline_then_the_board_shows_result_unknown(
    tmp_path, clock
):
    """Risk: the chef is told "failed" for a change that is stored, or a stale command is sent again (3.8)."""
    board, ledger = Board(clock, "c1"), Ledger(clock, crash_after_store=1)
    shop = Shop(tmp_path, board, ledger)
    shop.run_until_crash(Model(TOTAL))
    clock.t += 600
    shop.start(Model(TOTAL)).run_once()
    assert ledger.posts == 1 and len(ledger.lines) == 1
    assert board.rows["c1"] == {
        "status": "failed",
        "claimed_at": board.rows["c1"]["claimed_at"],
        "result": {"error": "result_unknown", "detail": "deadline"},
    }
    assert board.working() == []
    shop.finish()


def test_given_a_crash_before_anything_was_sent_when_restarted_after_the_deadline_then_it_fails_with_no_line(
    tmp_path, clock
):
    """Risk: a command from long ago is carried out on a day the chef no longer looks at (3.2, 7.5)."""
    board, ledger = Board(clock, "c1"), Ledger(clock)
    shop = Shop(tmp_path, board, ledger)
    shop.run_until_crash(Model(Crash()))
    clock.t += 600
    shop.start(Model(TOTAL)).run_once()
    assert ledger.posts == 0
    assert board.rows["c1"]["result"] == {"error": "assistant_error", "detail": "deadline"}
    assert board.working() == []
    shop.finish()


def test_given_a_crash_between_the_outcome_and_the_answer_when_restarted_then_the_stored_result_is_sent_once(
    tmp_path, clock
):
    """Risk: the chef stays on "working" although the line is stored, or the restart writes it again (3.6)."""
    board, ledger = Board(clock, "c1", crash_on_finish=1), Ledger(clock)
    shop = Shop(tmp_path, board, ledger)
    shop.run_until_crash(Model(TOTAL))
    assert shop.row("c1") is None and shop.queue.depth("replies.voice") == 1
    clock.t += 600  # the deadline is for the work; a stored result is acked whenever the Assistant is back
    model = Model(TOTAL)
    shop.start(model).run_once()
    assert model.calls == 0 and ledger.posts == 1
    assert board.rows["c1"]["status"] == "done" and board.working() == []
    shop.finish()


def test_given_a_clean_stop_while_waiting_for_a_retry_when_restarted_then_no_try_is_counted_and_it_is_done(
    tmp_path, clock
):
    """Risk: a stop loses the command or spends one of its tries (1.3, 6.5)."""
    board, ledger = Board(clock, "c1"), Ledger(clock)
    shop = Shop(tmp_path, board, ledger)
    shop.start(Model(ModelUnavailable("down")), wait=lambda _: True).run()
    assert shop.row("c1") == "ready"
    clock.t += 10
    shop.start(Model(TOTAL)).run_once()
    assert board.rows["c1"]["status"] == "done" and len(ledger.lines) == 1 and board.working() == []
    shop.finish()


@pytest.mark.xfail(
    strict=True,
    reason="the tries are counted in the worker's memory (3.task-worker-refactor): a command that crashes every start "
    "is never given up. Needs a durable worker state.",
)
def test_given_a_command_that_crashes_every_start_then_it_is_given_up_after_the_last_try_and_reported(tmp_path, clock):
    """Risk: one command crashes the Assistant at every start and blocks every later one (1.4)."""
    board, ledger = Board(clock, "c1", "c2"), Ledger(clock)
    shop = Shop(tmp_path, board, ledger, max_attempts=3)
    for _ in range(3):
        shop.run_until_crash(Model(Crash()))
    shop.start(Model(TOTAL)).run_once()  # recover() gave c1 up: its ack goes first
    assert board.rows["c1"]["result"] == {"error": "assistant_error", "detail": "interrupted"}
    assert shop.row("c1") is None
    shop.start(Model(TOTAL)).run_once()
    assert board.rows["c2"]["status"] == "done" and board.working() == []
    shop.finish()


def test_given_a_restart_then_a_command_the_lease_gives_out_again_is_handled_again_and_makes_no_second_line(
    tmp_path, clock
):
    """Risk: the board's re-offer of a command after the lease writes a second line (3.9, 7.2). The queue keeps no
    keys: the command is handled again, and the ledger's idempotency key makes its line a replay."""
    board, ledger = Board(clock, "c1"), Ledger(clock)
    shop = Shop(tmp_path, board, ledger)
    shop.start(Model(TOTAL)).run_once()
    board.rows["c1"]["status"] = "processing"  # the board lost the result and gives the command out again
    clock.t += LEASE + 1
    shop.start(Model(TOTAL)).run_once()
    assert ledger.posts == 2 and len(ledger.lines) == 1  # handled again: the second POST is a replay
    assert board.working() == []
    shop.finish()

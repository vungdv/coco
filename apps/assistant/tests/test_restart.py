"""Crash and restart (order-intake 2.design.md "Attempts", "checkpoint"; preorder 6.1, 6.2): the SQLite event
queue, the real Zalo adapter, `zalo` intent, Order Assistant and journal, a fake model and a fake ledger with the Order
API's idempotency rule.

A "process" is a queue on the file, an Order Assistant and an adapter. An unclean exit is a `Crash` (a BaseException,
which nothing catches): the process is abandoned without stopping, and the next one opens the same file and recovers.
Every test checks that no second line is written and nothing is lost.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest

from assistant.channels.zalo import ZaloChannel
from assistant.contracts.outcome import from_event
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.contracts.zalo_message import MESSAGE_V1
from assistant.events import (
    VN_TZ,
    FailureKind,
    Message,
    MessageReceived,
    Order,
    OrderPublished,
    PublishFailed,
)
from assistant.intake_queue import open_queue
from assistant.journal import Journal, SqliteJournalStore
from assistant.order_assistant import ModelRequest, OrderAssistant, Runner
from assistant.order_assistant.outcomes import not_an_order
from assistant.order_assistant.preorder import PreorderIntent
from assistant.order_assistant.preorder.prompt import PREORDER_QUERY
from assistant.order_assistant.status import PipelineStatus

SENT = datetime(2026, 12, 13, 9, 0, tzinfo=VN_TZ)
TEXT = "mai cho chị 2 phần SECRETMARK"


def msg(k: str) -> Message:
    return Message(f"g1/{k}", "Bếp", "Mai", False, TEXT, SENT, "42")


class Ledger:
    """The Order API's rule: one line per (source, external_id); a replay with the same content is 200, with other
    content 409 idempotency_conflict."""

    def __init__(self) -> None:
        self.lines: dict[tuple[str, str], tuple] = {}
        self.posts: list[tuple[str, int]] = []

    def post(self, o: Order) -> int:
        k, content = (o.source, o.key), (o.op, o.qty, o.date, o.message, o.placed_at, o.customer_id)
        status = 201 if k not in self.lines else (200 if self.lines[k] == content else 409)
        self.lines.setdefault(k, content)
        self.posts.append((o.key, status))
        return status


class Crash(BaseException):
    """The process dies here: power cut, kill -9."""


class Model:
    """Answers a different number on each call for the same message, so asking it twice shows as a conflict."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.silent: set[str] = set()  # the process dies while the model is still working on these
        self.not_orders: set[str] = set()

    def answer(self, m: Message) -> int | None:
        """The quantity, or None when the message is not an order."""
        self.calls.append(m.key)
        if m.key in self.silent:
            raise Crash
        if m.key in self.not_orders:
            return None
        return 1 + sum(1 for c in self.calls if c == m.key)


class ScriptedIntent(PreorderIntent):
    """The real `zalo` intent, with what it reads from a message given by `Model`."""

    def __init__(self, model: Model, status: PipelineStatus) -> None:
        super().__init__(self, status)  # it is its own model: `ask` below
        self.scripted = model

    def get_request(self, case):
        self.case = case
        return ModelRequest(PREORDER_QUERY, "", "")

    def ask(self, query, instructions, prompt, *, timeout=None):
        return self.scripted.answer(self.case.message)

    def plan(self, case, qty):
        if qty is None:
            return not_an_order("receipt")
        m = case.message
        return Order(m.key, m.sender, qty, "2026-12-14", m.text, m.sent_at, "zalo:42")


class Process:
    def __init__(self, path, model: Model, ledger: Ledger, *, max_attempts: int = 5, lose_answers=()) -> None:
        self.path = path
        self.q = open_queue(path)
        self.store = SqliteJournalStore(path)
        lost = set(lose_answers)

        class Publisher:
            def publish_now(self, o: Order, traceparent: str | None = None, *, timeout: float | None = None):
                status = ledger.post(o)
                if o.key in lost:
                    raise Crash  # the line is written, but its answer never comes back
                if status in (200, 201):
                    return OrderPublished(o.key)
                return PublishFailed(o.key, FailureKind.PERMANENT, status, "idempotency_conflict")

        board = PipelineStatus(lambda: 0)
        self.assistant = OrderAssistant(
            [ScriptedIntent(model, board)], Publisher(), Journal(self.q, self.store), max_attempts=max_attempts
        )
        self.runner = Runner(self.q, self.assistant, tick_seconds=0.01)
        self.channel = ZaloChannel(self.q)
        self.recovery = self.q.recovered

    def read(self, *messages: Message) -> None:
        for m in messages:
            self.channel.notify(MessageReceived(m))
        self.resume()

    def resume(self) -> None:
        """Handle what is due, until there is nothing or the process dies."""
        try:
            while self.runner.step():
                pass
        except Crash:
            pass

    def stop_cleanly(self) -> None:
        self.runner.stop()
        self.runner.run()
        self.q.shutdown()

    def state(self, k: str) -> str | None:
        """The stored input's state, "ready" or "inflight"; None when the file no longer has it (it was acked)."""
        row = self.look("SELECT inflight FROM event WHERE queue = 'inbox.zalo' AND id = ?", k)
        return None if row is None else ("inflight" if row[0] else "ready")

    def outcome(self, k: str) -> tuple[str, str] | None:
        """The journal's row for the input: (status, reason)."""
        return self.look("SELECT status, reason FROM journal WHERE channel = 'zalo' AND key = ?", k)

    def look(self, sql: str, k: str):
        db = sqlite3.connect(self.path)
        try:
            return db.execute(sql, (f"g1/{k}",)).fetchone()
        finally:
            db.close()


def one_line_each(ledger: Ledger, *keys: str) -> bool:
    return sorted(k for _s, k in ledger.lines) == sorted(f"g1/{k}" for k in keys) and all(
        s != 409 for _k, s in ledger.posts
    )


def test_given_an_unclean_exit_mid_event_when_restarted_then_it_is_handled_once_and_nothing_is_lost(tmp_path):
    """Risk: a crash while the model is thinking loses the message, or the next start writes it twice (1.1, 1.4)."""
    model, ledger = Model(), Ledger()
    model.silent.add("g1/a")
    p1 = Process(tmp_path / "intake.db", model, ledger)
    p1.read(msg("a"), msg("b"))
    assert p1.state("a") == "inflight"  # the power goes off here
    model.silent.clear()
    p2 = Process(tmp_path / "intake.db", model, ledger)
    assert p2.recovery == 1
    p2.resume()
    assert one_line_each(ledger, "a", "b")
    assert p2.state("a") is None and p2.outcome("a") == ("done", "")
    assert p2.state("b") is None and p2.outcome("b") == ("done", "")


def test_given_a_post_whose_answer_never_came_when_restarted_then_the_model_is_asked_again_and_no_second_line_is_made(
    tmp_path,
):
    """Risk (a known cost of the in-memory worker state): the stored line dies with the process, so the retry asks the
    model again, may get another number, and the ledger refuses it (409). It must never write a second line."""
    model, ledger = Model(), Ledger()
    p1 = Process(tmp_path / "intake.db", model, ledger, lose_answers={"g1/a"})
    p1.read(msg("a"))
    assert ledger.posts == [("g1/a", 201)] and p1.state("a") == "inflight"  # written, answer lost, then a crash
    p2 = Process(tmp_path / "intake.db", model, ledger)
    p2.resume()
    assert model.calls == ["g1/a", "g1/a"]  # asked again: nothing was stored across the restart
    assert sorted(k for _s, k in ledger.lines) == ["g1/a"]  # still one line
    assert p2.outcome("a")[0] == OutcomeStatus.FAILED


def test_given_a_clean_stop_mid_event_when_restarted_then_it_is_handled_once(tmp_path):
    """Risk: stopping the Assistant leaves its event in flight, or the late try writes a line (1.3)."""
    import threading

    model, ledger = Model(), Ledger()
    entered, release = threading.Event(), threading.Event()
    p1 = Process(tmp_path / "intake.db", model, ledger)
    p1.assistant.intents[MESSAGE_V1].ask = lambda *_, **__: (entered.set(), release.wait(5), 2)[-1]
    p1.runner.stop_timeout_seconds = 0.05
    running = threading.Thread(target=p1.runner.run)
    running.start()
    p1.channel.notify(MessageReceived(msg("a")))
    assert entered.wait(2)
    p1.runner.stop()
    running.join(2)
    release.set()
    p1.runner.worker_thread.join(2)
    assert not running.is_alive() and not p1.runner.worker_thread.is_alive() and ledger.posts == []
    p1.q.shutdown()
    p2 = Process(tmp_path / "intake.db", model, ledger)
    assert p2.recovery == 0
    p2.resume()
    assert p2.state("a") is None and one_line_each(ledger, "a")


def test_given_messages_already_handled_when_they_are_read_again_after_a_restart_then_no_second_line_is_made(tmp_path):
    """Risk: the backfill after a restart writes a second line for each message of the last days. The queue keeps no
    keys, so each is handled again (the model is asked again, and this one answers another number): the ledger refuses
    the changed line (409), and the journal keeps its first row (order-intake 1.2)."""
    model, ledger = Model(), Ledger()
    model.not_orders.add("g1/c")
    p1 = Process(tmp_path / "intake.db", model, ledger)
    p1.read(msg("a"), msg("b"), msg("c"))
    p1.stop_cleanly()
    p2 = Process(tmp_path / "intake.db", model, ledger)
    p2.read(msg("a"), msg("b"), msg("c"))
    assert sorted(k for _s, k in ledger.lines) == ["g1/a", "g1/b"]  # still one line each
    assert p2.outcome("a") == ("done", "") and p2.outcome("b") == ("done", "")
    p2.q.shutdown()


@pytest.mark.xfail(
    strict=True,
    reason="the tries are counted in the worker's memory (3.task-worker-refactor): a message that crashes every start "
    "is never given up. Needs a durable worker state.",
)
def test_given_a_message_that_crashes_every_start_then_it_is_given_up_and_the_queue_moves_on(tmp_path):
    """Risk: one poison message stops the Assistant for ever (1.4). It is given up before its text is read."""
    model, ledger = Model(), Ledger()
    model.silent.add("g1/a")
    p = Process(tmp_path / "intake.db", model, ledger, max_attempts=3)
    p.read(msg("a"), msg("b"))
    for _ in range(2):  # it crashes the process on every start
        p = Process(tmp_path / "intake.db", model, ledger, max_attempts=3)
        p.resume()
    p = Process(tmp_path / "intake.db", model, ledger, max_attempts=3)
    assert p.recovery == 1
    p.resume()
    assert p.outcome("a") == (OutcomeStatus.RETRY_CAP, "interrupted")
    assert one_line_each(ledger, "b")


def acked_but_not_journaled(tmp_path, model, ledger) -> Process:
    """A process that handled message "a" and died after the ack, before the journal wrote its row."""
    p = Process(tmp_path / "intake.db", model, ledger)
    p.assistant.journal.drain = lambda: 0  # type: ignore[method-assign]
    p.channel.notify(MessageReceived(msg("a")))
    assert p.runner.step()
    return p


def test_given_a_crash_between_the_ack_and_the_journal_then_the_next_start_writes_the_row_once(tmp_path):
    """Risk: an outcome that was acked but not yet journaled is lost, and the audit log misses a message (2.4)."""
    model, ledger = Model(), Ledger()
    model.not_orders.add("g1/a")
    p1 = acked_but_not_journaled(tmp_path, model, ledger)
    assert p1.state("a") is None and p1.outcome("a") is None
    p2 = Process(tmp_path / "intake.db", model, ledger)
    p2.resume()
    assert p2.outcome("a") == ("not_an_order", "receipt")
    assert sqlite3.connect(tmp_path / "intake.db").execute("SELECT COUNT(*) FROM journal").fetchone()[0] == 1


def test_given_a_crash_between_the_journal_write_and_its_ack_then_the_row_is_not_written_twice(tmp_path):
    """Risk: the audit log lists a message twice, or the restart cannot journal because the row exists."""
    model, ledger = Model(), Ledger()
    model.not_orders.add("g1/a")
    p1 = acked_but_not_journaled(tmp_path, model, ledger)
    d = p1.q.consume(["journal"])  # the journal took the outcome and wrote the row, and the process died
    assert d is not None
    assert p1.store.add(from_event(d), 1.0)
    p2 = Process(tmp_path / "intake.db", model, ledger)
    assert p2.recovery == 1
    p2.resume()
    db = sqlite3.connect(tmp_path / "intake.db")
    assert db.execute("SELECT COUNT(*) FROM journal").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM event WHERE queue = 'journal'").fetchone()[0] == 0


def test_given_every_event_closed_then_no_message_text_is_left_in_the_file(tmp_path):
    """Risk: customer messages pile up on the shop's disk (2.3, Q-SEC-10)."""
    model, ledger = Model(), Ledger()
    model.not_orders.add("g1/b")
    p = Process(tmp_path / "intake.db", model, ledger)
    p.read(msg("a"), msg("b"))
    p.stop_cleanly()
    assert b"SECRETMARK" not in (tmp_path / "intake.db").read_bytes()

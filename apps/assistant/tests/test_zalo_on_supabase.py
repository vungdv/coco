"""Zalo through the Supabase queue (ADR-0026): the real Zalo adapter publishes to the queue in Supabase, and the Order
Assistant takes each message from it, with a fake model and the Order API's idempotency rule, as test_restart.py does
on the SQLite file. Run against a local Supabase with `pytest -m supabase`.

A "process" is an adapter on the queue, an Order Assistant and a Zalo channel. A restart is a new process after the
dead one's leases ran out.
"""

from __future__ import annotations

import pytest

from assistant.channels.zalo import ZaloChannel
from assistant.contracts.outcome import from_event
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.events import FailureKind, MessageReceived, Order, OrderPublished, PublishFailed
from assistant.intake_queue import SupabaseEventQueue
from assistant.journal import Journal, MemoryJournalStore
from assistant.order_assistant import OrderAssistant, Runner
from assistant.order_assistant.status import PipelineStatus
from tests.test_restart import Crash, Ledger, Model, ScriptedIntent, msg

pytestmark = pytest.mark.supabase


class Process:
    def __init__(self, supabase, model: Model, ledger: Ledger, store: MemoryJournalStore | None = None) -> None:
        self.q = SupabaseEventQueue(supabase.url, supabase.api_key, poll_interval=0.05)
        self.store = store or MemoryJournalStore()

        class Publisher:
            def publish_now(self, o: Order, traceparent: str | None = None, *, timeout: float | None = None):
                status = ledger.post(o)
                if status in (200, 201):
                    return OrderPublished(o.key)
                return PublishFailed(o.key, FailureKind.PERMANENT, status, "idempotency_conflict")

        self.assistant = OrderAssistant(
            [ScriptedIntent(model, PipelineStatus(lambda: 0))], Publisher(), Journal(self.q, self.store)
        )
        self.runner = Runner(self.q, self.assistant, tick_seconds=0.01)
        self.channel = ZaloChannel(self.q)

    def read(self, *messages) -> None:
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

    def outcome(self, key: str) -> tuple[str, str] | None:
        """The journal's row for the input: (status, reason)."""
        row = self.store.rows.get(("zalo", f"g1/{key}"))
        return None if row is None else (row[0].outcome.status, row[0].outcome.reason)

    def stop(self) -> None:
        self.q.shutdown()


@pytest.fixture
def supabase(local_supabase):
    local_supabase.empty()
    return local_supabase


def one_line_each(ledger: Ledger, *keys: str) -> bool:
    return sorted(k for _s, k in ledger.lines) == sorted(f"g1/{k}" for k in keys) and all(
        s != 409 for _k, s in ledger.posts
    )


def test_given_zalo_messages_published_to_supabase_then_each_is_handled_once_and_the_queue_is_left_empty(supabase):
    """Risk: a message published to the remote queue is lost, handled twice, or left behind."""
    model, ledger = Model(), Ledger()
    model.not_orders.add("g1/c")
    p = Process(supabase, model, ledger)
    p.read(msg("a"), msg("b"), msg("c"))
    assert one_line_each(ledger, "a", "b")
    assert p.outcome("a") == ("done", "") and p.outcome("c") == (OutcomeStatus.NOT_AN_ORDER, "receipt")
    assert p.q.depth("inbox.zalo") == 0 and p.q.depth("journal") == 0
    p.stop()


def test_given_the_process_dies_mid_event_when_the_lease_runs_out_then_the_next_process_handles_it_once(supabase):
    """Risk: an event held by a dead process is stuck for ever, or is handled twice (1.1, 1.4)."""
    model, ledger = Model(), Ledger()
    model.silent.add("g1/a")
    p1 = Process(supabase, model, ledger)
    p1.read(msg("a"), msg("b"))
    assert p1.q.depth("inbox.zalo") == 2  # "a" is held by the dead process, "b" waits behind it
    p1.stop()
    model.silent.clear()
    supabase.let_leases_run_out()
    p2 = Process(supabase, model, ledger)
    p2.resume()
    assert one_line_each(ledger, "a", "b")
    assert p2.outcome("a") == ("done", "") and p2.outcome("b") == ("done", "")
    assert p2.q.depth("inbox.zalo") == 0
    p2.stop()


def test_given_messages_read_again_after_a_restart_then_no_second_line_is_made(supabase):
    """Risk: the backfill after a restart writes a second line for each message of the last hour. The queue keeps no
    keys, so each is handled again, and the ledger refuses the changed line (409) without a second one."""
    model, ledger, store = Model(), Ledger(), MemoryJournalStore()
    p1 = Process(supabase, model, ledger, store)
    p1.read(msg("a"), msg("b"))
    p1.stop()
    p2 = Process(supabase, model, ledger, store)
    p2.read(msg("a"), msg("b"))
    assert sorted(k for _s, k in ledger.lines) == ["g1/a", "g1/b"]  # still one line each
    assert p2.outcome("a") == ("done", "")  # the journal keeps its first row
    p2.stop()


def test_given_a_message_published_then_the_event_in_supabase_is_the_one_the_journal_reads_back(supabase):
    """Risk: the outcome event is stored changed, so the journal cannot read it (the audit view breaks)."""
    model, ledger = Model(), Ledger()
    model.not_orders.add("g1/a")
    p = Process(supabase, model, ledger)
    p.assistant.journal.drain = lambda: 0  # type: ignore[method-assign]  # leave the outcome in the queue
    p.read(msg("a"))
    event = p.q.consume(["journal"])
    reported = from_event(event)
    assert (reported.channel, reported.key, reported.outcome.status) == ("zalo", "g1/a", OutcomeStatus.NOT_AN_ORDER)
    p.stop()

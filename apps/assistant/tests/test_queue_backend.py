"""The composition root picks the queue the config names (ADR-0026)."""

from __future__ import annotations

from assistant.app_factory import _open_queue
from assistant.config import Config
from assistant.intake_queue import SqliteEventQueue, SupabaseEventQueue
from tests.config_env import env


def test_given_the_default_backend_then_the_queue_is_the_sqlite_file(tmp_path):
    """Risk: a shop that did not ask for Supabase loses its queue."""
    q = _open_queue(Config.from_env(env(tmp_path)))
    assert isinstance(q, SqliteEventQueue)
    q.shutdown()


def test_given_the_supabase_backend_then_the_queue_is_the_api_and_the_journal_file_still_exists(tmp_path):
    """Risk: the journal has no table to write to, because the SQLite queue's migration created it (ADR-0026)."""
    config = Config.from_env(env(tmp_path, QUEUE_BACKEND="supabase"))
    q = _open_queue(config)
    assert isinstance(q, SupabaseEventQueue) and config.pipeline.queue_db_path.exists()
    q.shutdown()

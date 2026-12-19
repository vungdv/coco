"""Fixtures shared by the Assistant's tests."""

from __future__ import annotations

import pytest
import requests

from tests.intake_queue.local_supabase import LocalSupabase
from tests.outside import Outside


@pytest.fixture(scope="session")
def local_supabase():
    """The local Supabase with the Event Queue API served (`supabase start`, then `supabase functions serve`)."""
    try:
        local = LocalSupabase()
    except requests.RequestException as e:
        pytest.skip(f"no local Supabase to run the queue contract against: {type(e).__name__}")
    yield local
    local.drop()


@pytest.fixture
def outside():
    o = Outside()
    yield o
    o.server.shutdown()
    o.server.server_close()

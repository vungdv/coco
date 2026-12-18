from __future__ import annotations

import pytest
import requests

from tests.local_supabase import LocalSupabase


@pytest.fixture(scope="session")
def local_supabase():
    """The local Supabase with the Event Queue API served (`supabase start`, then `supabase functions serve`)."""
    try:
        local = LocalSupabase()
    except requests.RequestException as e:
        pytest.skip(f"no local Supabase to publish to: {type(e).__name__}")
    yield local
    local.drop()

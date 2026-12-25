"""How long the worker waits after each failure."""

import random

import pytest

from assistant.backoff import Backoff


def test_the_step_doubles_up_to_a_minute_and_starts_again_after_a_success(monkeypatch: pytest.MonkeyPatch) -> None:
    """Given failures in a row, when each wait is asked for, then it is picked between 0 and a step that doubles from
    2 to 60 seconds, and a success starts it again: protects a service that is down from a flood of tries."""
    picked: list[tuple[float, float]] = []
    monkeypatch.setattr(random, "uniform", lambda low, high: picked.append((low, high)) or high)
    backoff = Backoff()

    for _ in range(7):
        backoff.next()
    backoff.reset()
    backoff.next()

    assert picked == [(0, step) for step in (2, 4, 8, 16, 32, 60, 60, 2)]


def test_two_assistants_do_not_wait_the_same_time() -> None:
    """Given two workers that fail together, when they wait, then their waits differ: protects Supabase from every
    restaurant coming back at once after an outage."""
    first, second = Backoff(), Backoff()

    assert [first.next() for _ in range(5)] != [second.next() for _ in range(5)]

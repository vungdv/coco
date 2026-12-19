"""What became of each input, for the tests: the outcome its intent is told after the ack, in the order they ended.

The Assistant keeps no record of its own (ADR-0030), so a test watches the intents. Test support only.
"""

from __future__ import annotations

from collections.abc import Iterable

from assistant.contracts.outcome import Outcome
from assistant.order_assistant.intent import AnyIntent


class Ended:
    def __init__(self, intents: Iterable[AnyIntent]) -> None:
        self.all: list[tuple[str, str, Outcome]] = []  # (channel, the input's id, its outcome)
        for intent in intents:
            self._watch(intent)

    def _watch(self, intent: AnyIntent) -> None:
        settled = intent.settled

        def watched(case, d, order, outcome) -> None:
            self.all.append((intent.name, d.id, outcome))
            settled(case, d, order, outcome)

        intent.settled = watched  # type: ignore[method-assign]

    def outcome(self, channel: str, key: str) -> Outcome | None:
        """The input's last outcome; None when it has not ended."""
        return next((o for c, k, o in reversed(self.all) if (c, k) == (channel, key)), None)

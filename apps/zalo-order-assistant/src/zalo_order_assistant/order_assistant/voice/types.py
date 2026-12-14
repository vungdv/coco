"""What the voice intent reads from a command, and why it did nothing (spec v3 §4.4, §5). No logic, no I/O."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Parsed:
    """What was said: the name as spoken, total/add/reduce/cancel/delete, and the number."""

    customer: str = field(repr=False)
    op: str
    qty: int | None = None


@dataclass(frozen=True)
class VoiceRejection:
    """A command the voice intent refuses, with the `result` the board gets for it (§4.4)."""

    error: str
    detail: str = field(default="", repr=False)  # may be the spoken name: PATCH body only, never logs
    candidates: tuple[str, ...] = field(default=(), repr=False)

    def result(self) -> dict:
        out: dict = {"error": self.error}
        if self.detail:
            out["detail"] = self.detail
        if self.candidates:
            out["candidates"] = list(self.candidates)
        return out

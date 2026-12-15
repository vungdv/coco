"""The model query: what one use of the model asks for (ADR-0019 step 3, ADR-0020).

A query names the use and the type of its answer. It is not an Order Assistant intent: each intent asks one query. The
words it sends (instructions and prompt) belong to the use and may change per call, as the Zalo prompt does with the
message's day. Code picks the query; the text never does.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel


@dataclass(frozen=True)
class ModelQuery[A: BaseModel]:
    name: str  # "zalo" or "voice": the span's agent name and the log's
    answer_type: type[A]  # the shape of the one answer; its meaning is checked by the use's code, never asked again

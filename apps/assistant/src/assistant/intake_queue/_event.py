"""The envelope of every event: a CloudEvents 1.0 event (structured JSON mode), with the distributed-tracing extension
(`traceparent`) and the `replyto` extension (ADR-0021 "Events and queues").

The queue reads only `id`, `source` and `type`, and stores the rest without reading it: `data` belongs to the producer
and the consumer. An attribute this class does not name (`tracestate`, `dataschema`, any other extension) is kept in
`extensions` and written back unchanged, as the spec asks of an intermediary.
Spec: docs/specs/order-intake/2.design.md "Envelope".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

SPECVERSION = "1.0"
JSON = "application/json"
_ATTRIBUTE_NAME = re.compile(r"[a-z0-9]{1,20}")  # CloudEvents 1.0 "Attribute Naming Convention"
_NAMED = frozenset(
    {"specversion", "id", "source", "type", "datacontenttype", "time", "subject", "traceparent", "replyto", "data"}
)

# https://github.com/cloudevents/spec
@dataclass(frozen=True)
class CloudEvent:
    id: str
    source: str  # with `id`, unique (CloudEvents 1.0): the key a queue deduplicates on
    type: str
    time: datetime | None = None  # tz-aware
    subject: str | None = None
    traceparent: str | None = None  # W3C Trace Context
    replyto: str | None = None  # the name of the queue that wants the answer; the queue never reads it
    data: Any = field(default=None, repr=False)  # opaque to the queue; may hold message text, so never logged
    specversion: str = SPECVERSION
    datacontenttype: str = JSON
    extensions: dict[str, Any] = field(default_factory=dict)  # every other attribute, kept as it came

    def __post_init__(self) -> None:
        if not self.id or not self.source or not self.type:
            raise ValueError("a CloudEvent needs an id, a source and a type")
        if self.time is not None and self.time.tzinfo is None:
            raise ValueError("time must be tz-aware")
        if self.specversion != SPECVERSION:
            raise ValueError(f"specversion must be {SPECVERSION}")
        for name in self.extensions:
            if name in _NAMED or not _ATTRIBUTE_NAME.fullmatch(name):
                raise ValueError(f"{name!r} is not a valid extension attribute name")

    def to_dict(self) -> dict[str, Any]:
        """Structured-mode JSON object; optional attributes that are not set are left out."""
        out: dict[str, Any] = {
            "specversion": self.specversion,
            "id": self.id,
            "source": self.source,
            "type": self.type,
            "datacontenttype": self.datacontenttype,
        }
        for name in ("subject", "traceparent", "replyto", "data"):
            if (value := getattr(self, name)) is not None:
                out[name] = value
        if self.time is not None:
            out["time"] = self.time.isoformat()
        out.update(self.extensions)
        return out

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CloudEvent:
        t = d.get("time")
        return cls(
            id=d["id"],
            source=d["source"],
            type=d["type"],
            time=datetime.fromisoformat(t) if t else None,
            subject=d.get("subject"),
            traceparent=d.get("traceparent"),
            replyto=d.get("replyto"),
            data=d.get("data"),
            specversion=d.get("specversion", SPECVERSION),
            datacontenttype=d.get("datacontenttype", JSON),
            extensions={k: v for k, v in d.items() if k not in _NAMED},
        )

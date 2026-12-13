"""The envelope of every input: a CloudEvents 1.0 event (structured JSON mode, distributed-tracing extension).

ADR-0019 rule 3. The queue reads only these attributes; `data` belongs to the channel that put the event and to the
consumer that handles it, and the queue stores it without reading it. Spec: order-intake 2.design.md "Envelope".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

SPECVERSION = "1.0"
JSON = "application/json"
SOURCE_PREFIX = "/channels/"
_CHANNEL = re.compile(r"^/channels/([a-z][a-z0-9_-]*)(/|$)")


def channel_of(source: str) -> str:
    """The channel part of a `source`: `/channels/zalo/g123` -> `zalo`. Raises ValueError for any other shape."""
    m = _CHANNEL.match(source)
    if not m:
        raise ValueError("source must be /channels/<channel>/...")
    return m.group(1)


@dataclass(frozen=True)
class IntakeEvent:
    id: str
    source: str
    type: str
    time: datetime | None = None  # when the input was made (the customer wrote it); tz-aware
    subject: str | None = None
    traceparent: str | None = None  # W3C Trace Context, the CloudEvents distributed-tracing extension
    data: Any = field(default=None, repr=False)  # opaque to the queue; holds message text, so never logged
    specversion: str = SPECVERSION
    datacontenttype: str = JSON

    def __post_init__(self) -> None:
        if not self.id or not self.type:
            raise ValueError("a CloudEvent needs an id and a type")
        channel_of(self.source)
        if self.time is not None and self.time.tzinfo is None:
            raise ValueError("time must be tz-aware")
        if self.specversion != SPECVERSION:
            raise ValueError(f"specversion must be {SPECVERSION}")

    @property
    def channel(self) -> str:
        return channel_of(self.source)

    def to_dict(self) -> dict[str, Any]:
        """Structured-mode JSON object; optional attributes that are not set are left out."""
        out: dict[str, Any] = {
            "specversion": self.specversion,
            "id": self.id,
            "source": self.source,
            "type": self.type,
            "datacontenttype": self.datacontenttype,
        }
        if self.time is not None:
            out["time"] = self.time.isoformat()
        if self.subject is not None:
            out["subject"] = self.subject
        if self.traceparent is not None:
            out["traceparent"] = self.traceparent
        if self.data is not None:
            out["data"] = self.data
        return out

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> IntakeEvent:
        t = d.get("time")
        return cls(
            id=d["id"],
            source=d["source"],
            type=d["type"],
            time=datetime.fromisoformat(t) if t else None,
            subject=d.get("subject"),
            traceparent=d.get("traceparent"),
            data=d.get("data"),
            specversion=d.get("specversion", SPECVERSION),
            datacontenttype=d.get("datacontenttype", JSON),
        )

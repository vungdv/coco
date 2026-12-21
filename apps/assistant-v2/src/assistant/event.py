"""The envelope of every event the agent is given: a CloudEvents 1.0 event (structured JSON mode), with the attributes
of the current assistant's `CloudEvent` (docs/specs/order-intake/2.design.md "Envelope")."""

from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class CloudEvent(BaseModel):
    # An attribute not named here is kept, as the spec asks. An error never quotes the event: `data` holds a customer's
    # words (Q-SEC-4).
    model_config = ConfigDict(frozen=True, extra="allow", hide_input_in_errors=True)

    specversion: Literal["1.0"]
    id: str = Field(min_length=1)
    source: str = Field(min_length=1)  # with `id`, unique
    type: str = Field(min_length=1)
    time: AwareDatetime | None = None
    subject: str | None = None
    traceparent: str | None = None  # W3C Trace Context
    replyto: str | None = None  # the name of the queue that wants the answer
    datacontenttype: str = "application/json"
    data: Any = Field(default=None, repr=False)  # its shape depends on `type`

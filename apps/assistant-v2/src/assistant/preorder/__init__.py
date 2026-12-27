"""One message in which a customer may pre-order: what the model is told (prompt), the forms it answers in
(answers) and the guard around it (guard)."""

from datetime import date

from assistant.event import CloudEvent
from assistant.vietnamese import VN_TZ

# The Zalo reader publishes this event and owns its schema:
# apps/zalo-reader/contracts/intake.zalo.message.v1.schema.json
ZALO_MESSAGE_V1 = "intake.zalo.message.v1"


def text_and_day(event: CloudEvent) -> tuple[str, date]:
    """The customer's words, and the day in Vietnam they were written, which "mai" (tomorrow) counts from. Raises
    ValueError when the event is not a well-formed Zalo message."""
    data = event.data
    if event.type != ZALO_MESSAGE_V1 or event.time is None:
        raise ValueError(f"not an {ZALO_MESSAGE_V1} event with a time")
    if not isinstance(data, dict) or not isinstance(data.get("text"), str):
        raise ValueError(f"an {ZALO_MESSAGE_V1} event needs a text")
    return data["text"], event.time.astimezone(VN_TZ).date()

"""What the model writes about a Zalo message: one of the two kinds of answer in the JSON object Pydantic AI asks for
when the answer is a choice between output functions (`NativeOutput`)."""

import json

from pydantic_ai.messages import TextPart


def zalo_answer(kind: str, **data: object) -> TextPart:
    """The model's reply `{"result": {"kind": <kind>, "data": <data>}}`, such as `zalo_answer("ignore_message",
    reason="chat")`."""
    return TextPart(json.dumps({"result": {"kind": kind, "data": data}}))

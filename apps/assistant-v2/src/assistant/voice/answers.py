"""The form the model answers a spoken command in. The function turns the model's answer into a decision."""

from typing import Literal

from assistant.decision import KitchenCommand, NoCommandReason, NotACommand, VoiceOp


def voice_answer(
    tool: Literal["kitchen_command", "not_a_command"],
    customer: str | None = None,
    op: VoiceOp | None = None,
    qty: int | None = None,
    reason: NoCommandReason | None = None,
) -> KitchenCommand | NotACommand:
    """The JSON object the voice prompt asks for: the chef's command on one customer's order, or why there is none."""
    if tool == "not_a_command":
        return NotACommand(reason=reason or "unclear")
    if not customer or op is None:
        raise ValueError("a kitchen_command needs a customer and an op")
    return KitchenCommand(customer=customer, op=op, qty=qty)

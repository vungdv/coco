"""The pre-order intent's resolver: one checked answer and the event's own data become one order line.

- The customer is the event's `subject` (the sender's Zalo id), never the text or the answer (ADR-0019 rule 6). The
  ledger's conditional ops apply the line to that customer's order only; no lookup happens here.
- A message with no `subject` has no sender id to guard a change with. The shop's own message may then only add:
  any other op is sent as an unclear note with the reason `no_sender_id`, which changes no total. A customer's message
  whose bubble has no readable id stays keyed by the sender's name, and is counted when it settles.
- A customer's note opens their order when none is open (order-ledger 4.4), so no message is lost (spec preorder
  2.6). The shop's own message never opens one (5.5): its chat would make orders for the shop. An unclear note
  (`Checked.unclear`) carries its reason and is logged with it, never the text.
- A note needs words: the ledger refuses a blank one. An unclear message with no words is not an order, as before 2.6.
- The day is the one the code resolver found, else the day the message was written; never the model's.
"""

from __future__ import annotations

import logging
from datetime import date

from assistant.contracts.outcome import Outcome
from assistant.events import Op, Order
from assistant.order_assistant.outcomes import not_an_order
from assistant.order_assistant.preorder.case import PreorderCase
from assistant.order_assistant.preorder.checks import Checked, parse_model_date, unclear

MESSAGE_MAX_CHARS = 2000
NO_SENDER_ID = "no_sender_id"

log = logging.getLogger(__name__)


BLANK_NOTE = "blank note"
CHANGES = (Op.REDUCE, Op.SET, Op.CANCEL)


def resolve(case: PreorderCase, checked: Checked) -> Order | Outcome:
    m = case.message
    if m.is_self and not m.sender_id and checked.op is not Op.ADD and not checked.unclear:  # keep a reason it has
        checked = unclear(NO_SENDER_ID)
    if checked.op is Op.NOTE and not m.text.strip():
        return not_an_order(checked.unclear or BLANK_NOTE)
    when = case.day or case.created  # FR-6b: no day word -> the created date
    model_day = parse_model_date(checked.model_date)
    if model_day is not None and model_day != when:  # the model invented or miscounted a day: resolver wins
        model_text = model_day.isoformat() if isinstance(model_day, date) else model_day
        log.info("date_corrected key=%s model=%s resolved=%s", m.key, model_text, when.isoformat())
    if checked.unclear:
        log.info("order_unclear key=%s reason=%s", m.key, checked.unclear)
    log.info("order_extracted key=%s op=%s qty=%s date=%s", m.key, checked.op.value, checked.qty, when.isoformat())
    return Order(
        key=m.key,
        who=m.sender.strip(),
        qty=checked.qty,
        date=when.isoformat(),
        message=m.text[:MESSAGE_MAX_CHARS],
        placed_at=m.sent_at,
        customer_id=f"zalo:{m.sender_id}" if m.sender_id else "",
        op=checked.op,
        opens_order=not m.is_self,
        # spec preorder 4.9: a customer's change with nothing open is stored as a note, so it reaches the kitchen
        on_no_open_order=Op.NOTE if not m.is_self and checked.op in CHANGES else None,
        unclear=checked.unclear,
    )

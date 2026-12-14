"""The `zalo` intent's resolver: one checked answer and the event's own data become one order line.

- The customer is the event's `subject` (the sender's Zalo id), never the text or the answer (ADR-0019 rule 6). The
  ledger's conditional ops apply the line to that customer's order only; no lookup happens here.
- A message with no `subject` has no sender id to guard a change with. The shop's own message may then only add
  (`not_applied`, `no_sender_id` for any other op). A customer's message whose bubble has no readable id stays keyed by
  the sender's name, and is counted when it settles.
- The day is the one the code resolver found, else the day the message was written; never the model's.
"""

from __future__ import annotations

import logging
from datetime import date

from zalo_order_assistant.events import Op, Order
from zalo_order_assistant.intake_queue.port import Outcome
from zalo_order_assistant.order_assistant.outcomes import not_applied
from zalo_order_assistant.order_assistant.zalo.case import ZaloCase
from zalo_order_assistant.order_assistant.zalo.checks import Checked
from zalo_order_assistant.order_assistant.zalo.validate import parse_model_date

MESSAGE_MAX_CHARS = 2000
NO_SENDER_ID = "no_sender_id"

log = logging.getLogger(__name__)


def resolve(case: ZaloCase, checked: Checked) -> Order | Outcome:
    m = case.message
    if m.is_self and not m.sender_id and checked.op is not Op.ADD:
        return not_applied(NO_SENDER_ID)
    assert case.created is not None, "the guards run first"
    when = case.day or case.created  # FR-6b: no day word -> the created date
    model_day = parse_model_date(checked.model_date)
    if model_day is not None and model_day != when:  # the model invented or miscounted a day: resolver wins
        model_text = model_day.isoformat() if isinstance(model_day, date) else model_day
        log.info("date_corrected key=%s model=%s resolved=%s", m.key, model_text, when.isoformat())
    log.info("order_extracted key=%s op=%s qty=%s date=%s", m.key, checked.op.value, checked.qty, when.isoformat())
    return Order(
        m.key,
        m.sender.strip(),
        checked.qty,
        when.isoformat(),
        m.text[:MESSAGE_MAX_CHARS],
        m.sent_at,
        customer_id=f"zalo:{m.sender_id}" if m.sender_id else "",
        op=checked.op,
    )

# ADR-0009: A local language model understands messages; code checks every answer

- Status: Accepted; amended by [ADR-0017](0017-order-extractor-model-is-configurable.md) and [ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md) (the Zalo extractor and the voice worker may each use a hosted model); its "one answer, no tools" rule is superseded by [ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md) only for an intent that passes the gates for tools
- Date: 2026-11-23 (from Assistant spec v1 NFR-1, T4a); extended 2026-11-26 (v2 Z11) and 2026-11-28 (v3 V4, V5)

## Context and problem statement

Customer messages and chef commands are free Vietnamese text with abbreviations, typos and mishearings. Chat content is personal data and should stay at the shop.

## Considered options

1. A cloud model.
2. A local model (Ollama, `qwen2.5:7b-instruct`) on the shop's computer, with rules in code around it.
3. Rules only, no model.

## Decision outcome

Option 2. The model answers a tool call (what was asked, the op and the number). Code then decides what the model must not: the delivery day (the day-word resolver), whether the op's word and the number are written in the text, whether the name is in the text, and which customer the name matches. Text with the model's reply words never reaches it. A failed check is "not an order" or "not understood", never a guess.

### Consequences

- Good: chat text never leaves the shop's computer except as the order line itself (Q-SEC-7); a wrong answer costs a retry or an audit entry, not a wrong order (Q-INT-7). Measured: 99 % on 101 Zalo messages, 0 wrong actions on 81 commands.
- Bad: the shop's computer must run Ollama; one model serves Zalo and voice (risks R-5).

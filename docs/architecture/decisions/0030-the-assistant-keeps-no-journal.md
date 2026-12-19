# ADR-0030: The Assistant keeps no journal

- Status: Accepted
- Date: 2026-12-19
- Amends: [ADR-0021](0021-intake-queue-is-a-generic-event-queue.md) (the journal and its queue), [ADR-0026](0026-the-event-queue-lives-in-supabase-and-voice-uses-it.md) ("the journal stays as it is")

## Context and problem statement

The Assistant published the outcome of every message and spoken command to the `journal` queue. It then took each one back from that queue and wrote it to a file on the shop's computer, `data/intake.db`. The owner could list the inputs that made no order with an SQL query on that file, the audit log.

Since ADR-0026 the queue is in Supabase, so every outcome went to the cloud and back to reach a file on the same computer. The same facts are also in the Assistant's log, in one `event_settled` line for each input.

We decide whether the Assistant keeps the journal.

## Decision drivers

- **Simplicity**: one part, one queue and one local file fewer.
- **No private state on the shop's computer** that must be protected, backed up and moved.
- **An order must not go missing unseen.** This driver speaks for keeping the journal.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep the journal | A second copy of what the log says, read only by someone who runs SQL on the shop's computer |
| 2. Save a failed message as a note in the order book first, then remove the journal | The safer order: staff would see a failed message on the board. Not built yet |
| **3. Remove the journal now; the log is the only record** | **Chosen**, with the risks below accepted until option 2's note is built |

## Decision outcome

Option 3.

- **The journal, its queue and its file are gone.** So are the import of the older stores (`acked.db`, `audit.db`) and the settings `JOURNAL_DB_PATH`, `QUEUE_DB_PATH`, `AUDIT_DB_PATH` and `STATE_DB_PATH`.
- **An outcome is published only to the input's `replyto`.** A spoken command has one, so the chef's answer does not change. A Zalo message has none, so its outcome is only logged.
- **The log is the record.** Each input that ends writes one `event_settled` line with its key, status and reason, never its text. A failed or given-up message also writes a `message_failed` warning.
- **The outcome event keeps its shape**, so the board needs no change.
- **Existing files are left alone.** The Assistant no longer reads or writes them.

## Risks: messages that go missing

The queue still keeps every message until the Assistant has handled it, so nothing new is lost before that point. The risk is after it. When a message ends without an order, its text is erased from the queue, and the log line is the only trace on our side. The message itself is still in Zalo.

| # | What can happen | Effect | What limits it |
|---|---|---|---|
| 1 | **A message fails and nobody reads the log.** The model times out on every try or gives an unusable answer, the Order API refuses the line, or the sender has no readable name. | The kitchen never sees the order. The journal had the same weakness, but its list stayed until someone looked. | The `message_failed` warning (a message with no sender name logs only `message_skipped`, at INFO). The fix is option 2's note. |
| 2 | **The log is gone.** It goes to the terminal only. Closing the window, a restart of the computer or a long scroll loses it. | A missed message can no longer be found, nor counted. | Write the log to a file ([manual, section 6](../../../apps/assistant/README.md#6-finding-a-message-that-made-no-order)). Nothing does this by default. |
| 3 | **The Assistant dies between the ack and the log line.** | That one input has no trace at all. Before, its outcome waited in the queue for the next start. If it made an order, the order is saved. | The gap is a moment long. Reading the message again at the reader's next start handles it again, if it is within `BACKFILL_TIME`. |
| 4 | **`LOG_LEVEL` is set above `INFO`.** | `event_settled` and `message_skipped` are not written, so skipped messages and chat leave no trace. | The default is `INFO`. |
| 5 | **A message is read again after a restart and the model answers differently.** The Order API keeps the first line and answers `409`. | The log says `failed` for a message whose order is saved. Someone may add the order a second time. The journal kept the first outcome. | The reason is `publisher 409: idempotency_conflict`. Check the board before adding an order. |
| 6 | **A customer says an order is missing, days later.** | There is no list to check. Nobody can tell whether the message was read, skipped or failed. | Only a kept log, or Zalo itself. |

Risks 1, 2 and 6 are tracked as [R-11](../risks.md).

## Consequences

- Good: the Assistant writes no file of its own, so there is nothing to protect, back up or move.
- Good: outcomes nobody asked for no longer go through Supabase, and cannot pile up there while the Assistant is off.
- Good: each turn calls the queue less, because the journal was emptied before and after each event.
- Bad: the risks above.
- Bad: the Zalo service level objective can be measured only from a log that someone kept.
- To do once, at the update: delete the outcomes still waiting in the `journal` queue. Nothing reads them now, and those of spoken commands can hold a customer's name. The [manual](../../../apps/assistant/README.md#7-files-of-older-versions) has the steps.
- Going back to an older version starts the journal again, with a gap for the time between.

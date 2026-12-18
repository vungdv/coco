// The Assistant's answer to a spoken command is an `assistant.order.outcome.v1` event on the chef's reply queue
// (ADR-0026). This turns one into the command the board shows; it mirrors how the Assistant's voice channel once
// answered the Voice Command API: `done` when the line was saved, otherwise `failed` with a reason the board can read.
import type { CommandResult, VoiceCommand } from './voice'

/** A row of `event_queue` as the board reads it: only its own reply queue is visible to it (row level security). */
export interface ReplyRow {
  queue: string
  type: string
  subject: string | null // the command's id
  data: { status?: string; reason?: string; result?: CommandResult | null } | null
}

export const REPLY_QUEUE_PREFIX = 'replies.voice.'
const OUTCOME_V1 = 'assistant.order.outcome.v1'

/** The command this row answers, or null when it is not a voice answer. */
export function commandFromReply(row: ReplyRow): VoiceCommand | null {
  if (!row.queue.startsWith(REPLY_QUEUE_PREFIX) || row.type !== OUTCOME_V1 || !row.subject || !row.data?.status) return null
  const { status, reason, result } = row.data
  const done = status === 'done'
  return {
    id: row.subject,
    transcript: '', // the board already has what the chef said
    delivery_date: '',
    status: done ? 'done' : 'failed',
    result: result ?? (done ? null : { error: 'assistant_error', detail: reason || status }),
  }
}

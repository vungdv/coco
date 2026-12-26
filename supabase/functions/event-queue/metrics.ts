// The queue's numbers in the Prometheus text format (ADR-0042, docs/specs/monitoring/2.design.md).

/** One queue: how many events it holds, and when the oldest was stored, in Unix time; null when it is empty. */
export type QueueNumbers = { queue: string; messages: number; oldestTime: number | null }

/** The inboxes and their dead letters. Reply queues are left out: there is one for each member of staff. */
export const METRIC_QUEUES = ['inbox.zalo', 'inbox.voice', 'dead.inbox.zalo', 'dead.inbox.voice']

// https://prometheus.io/docs/instrumenting/exposition_formats/#basic-info
export const METRICS_TYPE = 'text/plain; version=0.0.4; charset=utf-8'

/** The names come from METRIC_QUEUES, so no label value needs escaping. */
export function metricsText(queues: QueueNumbers[]): string {
  const lines = [
    '# HELP bep_queue_messages Events in the queue, ready or leased.',
    '# TYPE bep_queue_messages gauge',
  ]
  for (const q of queues) lines.push(`bep_queue_messages{queue="${q.queue}"} ${q.messages}`)
  lines.push(
    '# HELP bep_queue_oldest_message_time_seconds When the oldest event of the queue was stored, in Unix time. Left out for an empty queue.',
    '# TYPE bep_queue_oldest_message_time_seconds gauge',
  )
  for (const q of queues) {
    if (q.oldestTime !== null) lines.push(`bep_queue_oldest_message_time_seconds{queue="${q.queue}"} ${q.oldestTime}`)
  }
  return lines.join('\n') + '\n'
}

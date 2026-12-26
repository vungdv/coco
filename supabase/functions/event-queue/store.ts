// The queue store for one caller: every call acts for the API key's restaurant, never one named in a request.
import type { QueueStore } from './handler.ts'

export type Rpc = (fn: string, args: Record<string, unknown>) => Promise<unknown>

export function queueStore(rpc: Rpc, restaurantId: string): QueueStore {
  const p_restaurant_id = restaurantId
  return {
    publish: (p_queue, p_event) => rpc('queue_publish', { p_restaurant_id, p_queue, p_event }),
    consume: (p_queues) => rpc('queue_consume', { p_restaurant_id, p_queues }) as Promise<unknown | null>,
    ack: async (p_seq, p_lease) => (await rpc('queue_ack', { p_restaurant_id, p_seq, p_lease })) === true,
    nack: async (p_seq, p_lease, p_requeue, p_delivery_failed) =>
      (await rpc('queue_nack', { p_restaurant_id, p_seq, p_lease, p_requeue, p_delivery_failed })) === true,
    reject: async (p_seq, p_lease, p_reason) =>
      (await rpc('queue_reject', { p_restaurant_id, p_seq, p_lease, p_reason })) === true,
    depth: async (p_queue) => Number(await rpc('queue_depth', { p_restaurant_id, p_queue })),
    metrics: async (p_queues) => {
      const rows = await rpc('queue_metrics', { p_restaurant_id, p_queues }) as
        { queue: string; messages: number; oldest_time: number | null }[]
      return rows.map((r) => ({ queue: r.queue, messages: r.messages, oldestTime: r.oldest_time }))
    },
  }
}

// Event Queue API for the Assistant, the Zalo reader and Prometheus (docs/specs/order-intake/2.design.md, contract: openapi.yaml). Routing, validation and HTTP mapping only: the store is injected, and it acts for the API
// key's restaurant. The queue never reads an event's `data`.
import { json, problem } from '../_shared/problem.ts'
import { METRIC_QUEUES, METRICS_TYPE, metricsText, type QueueNumbers } from './metrics.ts'

export interface QueueStore {
  /** Store the event, ready. Throws `{code: '22023' | '23502'}` for an event the queue refuses. */
  publish(queue: string, event: Record<string, unknown>): Promise<unknown>
  /** The next event under a lease: `{seq, lease, attempts, event}`, or null. */
  consume(queues: string[]): Promise<unknown | null>
  /** False when the caller does not hold the lease. */
  ack(seq: number, lease: string): Promise<boolean>
  /** Give the event back, counting the try when it failed. False when the caller does not hold the lease. */
  nack(seq: number, lease: string, requeue: boolean, deliveryFailed: boolean): Promise<boolean>
  /** Move the event to its dead-letter queue. False when the caller does not hold the lease. */
  reject(seq: number, lease: string, reason: string): Promise<boolean>
  depth(queue: string): Promise<number>
  /** One entry for each queue asked for, in that order, also for an empty one. */
  metrics(queues: string[]): Promise<QueueNumbers[]>
}

const MAX_BODY = 100_000
const MAX_QUEUES = 10
const MAX_REASON = 200
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)
const isName = (v: unknown): v is string => typeof v === 'string' && v.length >= 1 && v.length <= 100
const isText = (v: unknown) => typeof v === 'string' && v.length > 0

const validation = (fields: Record<string, string>) => problem(422, 'Validation failed', { error: 'validation_failed', fields })

async function bodyOf(req: Request): Promise<Record<string, unknown> | Response> {
  const text = await req.text()
  if (text.length > MAX_BODY) return problem(413, 'Payload Too Large')
  try {
    const body = JSON.parse(text)
    return isObject(body) ? body : validation({ body: 'must be a JSON object' })
  } catch {
    return problem(400, 'Malformed JSON')
  }
}

export async function handle(req: Request, store: QueueStore): Promise<Response> {
  // The gateway may or may not keep the /functions/v1 prefix: route on what follows the function name.
  const url = new URL(req.url)
  const target = (url.pathname.split('/event-queue')[1] ?? '').replace(/^\/|\/$/g, '')

  if (target === 'depth') {
    if (req.method !== 'GET') return problem(405, 'Method Not Allowed', {}, { allow: 'GET' })
    const queue = url.searchParams.get('queue')
    if (!isName(queue)) return validation({ queue: 'required, 1 to 100 characters' })
    return json(200, { depth: await store.depth(queue) })
  }
  if (target === 'metrics') {
    if (req.method !== 'GET') return problem(405, 'Method Not Allowed', {}, { allow: 'GET' })
    return new Response(metricsText(await store.metrics(METRIC_QUEUES)), { headers: { 'content-type': METRICS_TYPE } })
  }
  if (!['publish', 'consume', 'ack', 'nack', 'reject'].includes(target)) return problem(404, 'Not Found')
  if (req.method !== 'POST') return problem(405, 'Method Not Allowed', {}, { allow: 'POST' })
  const b = await bodyOf(req)
  if (b instanceof Response) return b

  if (target === 'publish') {
    const f: Record<string, string> = {}
    if (!isName(b.queue)) f.queue = 'required, 1 to 100 characters'
    const e = b.event
    if (!isObject(e)) f.event = 'must be a CloudEvent object'
    else for (const k of ['id', 'source', 'type']) if (!isText(e[k])) f[`event.${k}`] = 'required'
    if (Object.keys(f).length) return validation(f)
    try {
      await store.publish(b.queue as string, e as Record<string, unknown>)
    } catch (err) {
      const code = (err as { code?: string }).code
      if (code === '22023' || code === '23502') return validation({ event: 'not a valid CloudEvent' })
      throw err
    }
    return new Response(null, { status: 201 })
  }

  if (target === 'consume') {
    const q = b.queues
    if (!Array.isArray(q) || q.length < 1 || q.length > MAX_QUEUES || !q.every(isName)) {
      return validation({ queues: `a list of 1 to ${MAX_QUEUES} queue names` })
    }
    const got = await store.consume(q as string[])
    return got ? json(200, got) : new Response(null, { status: 204 })
  }

  const f: Record<string, string> = {}
  if (!Number.isSafeInteger(b.seq) || (b.seq as number) < 1) f.seq = 'must be a positive integer'
  if (typeof b.lease !== 'string' || !UUID.test(b.lease)) f.lease = 'must be a UUID'
  if (target === 'nack') {
    for (const k of ['requeue', 'delivery_failed']) if (b[k] !== undefined && typeof b[k] !== 'boolean') f[k] = 'must be a boolean'
  }
  if (target === 'reject' && (!isText(b.reason) || (b.reason as string).length > MAX_REASON)) {
    f.reason = `required, 1 to ${MAX_REASON} characters`
  }
  if (Object.keys(f).length) return validation(f)
  const seq = b.seq as number, lease = b.lease as string
  const held = target === 'ack'
    ? await store.ack(seq, lease)
    : target === 'nack'
    ? await store.nack(seq, lease, b.requeue !== false, b.delivery_failed === true)
    : await store.reject(seq, lease, b.reason as string)
  return held
    ? new Response(null, { status: 204 })
    : problem(409, 'Conflict', { error: 'lease_not_held', detail: 'this event is not in flight under that lease' })
}

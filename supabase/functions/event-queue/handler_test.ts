// Run: npx deno test supabase/functions
import { assertEquals } from 'jsr:@std/assert@1'
import { handle, type QueueStore } from './handler.ts'
import { queueStore } from './store.ts'

const LEASE = '11111111-2222-3333-4444-555555555555'
const BASE = 'http://x/event-queue'
const event = { id: 'm1', source: '/s', type: 't.v1', data: { text: 'hi' } }

const store = (over: Partial<QueueStore> = {}): QueueStore => ({
  publish: () => Promise.resolve(1),
  consume: () => Promise.resolve(null),
  ack: () => Promise.resolve(true),
  nack: () => Promise.resolve(true),
  reject: () => Promise.resolve(true),
  depth: () => Promise.resolve(0),
  ...over,
})
const post = (path: string, body: unknown) =>
  new Request(`${BASE}/${path}`, { method: 'POST', body: typeof body === 'string' ? body : JSON.stringify(body) })

// Main scenarios
Deno.test('Given an event, When published, Then 201 and the store gets the queue and the event as sent', async () => {
  let got: unknown[] = []
  const r = await handle(post('publish', { queue: 'a', event }), store({ publish: (q, e) => (got = [q, e], Promise.resolve(1)) }))
  assertEquals([r.status, got], [201, ['a', event]])
})
Deno.test('Given a ready event, When consumed, Then 200 with the event, its lease and its failed tries', async () => {
  const taken = { seq: 3, lease: LEASE, attempts: 2, event }
  const r = await handle(post('consume', { queues: ['a', 'b'] }), store({ consume: () => Promise.resolve(taken) }))
  assertEquals([r.status, await r.json()], [200, taken])
})
Deno.test('Given nothing ready, When consumed, Then 204 so the Assistant just waits', async () => {
  assertEquals((await handle(post('consume', { queues: ['a'] }), store())).status, 204)
})
Deno.test('Given a held lease, When acked or nacked, Then 204', async () => {
  for (const path of ['ack', 'nack']) assertEquals((await handle(post(path, { seq: 3, lease: LEASE }), store())).status, 204)
})
Deno.test('Given a nack without requeue, Then the store is told to drop it; with none given, to requeue', async () => {
  const seen: boolean[] = []
  const s = store({ nack: (_s, _l, requeue) => (seen.push(requeue), Promise.resolve(true)) })
  await handle(post('nack', { seq: 3, lease: LEASE, requeue: false }), s)
  await handle(post('nack', { seq: 3, lease: LEASE }), s)
  assertEquals(seen, [false, true])
})
Deno.test('Given a nack, Then the try counts only when it says the delivery failed', async () => {
  const seen: boolean[] = []
  const s = store({ nack: (_s, _l, _r, failed) => (seen.push(failed), Promise.resolve(true)) })
  await handle(post('nack', { seq: 3, lease: LEASE, delivery_failed: true }), s)
  await handle(post('nack', { seq: 3, lease: LEASE }), s)
  assertEquals(seen, [true, false])
})
Deno.test('Given a held lease, When rejected, Then 204 and the store gets the reason', async () => {
  let got: unknown[] = []
  const s = store({ reject: (...args) => (got = args, Promise.resolve(true)) })
  const r = await handle(post('reject', { seq: 3, lease: LEASE, reason: 'order book: HTTP 422' }), s)
  assertEquals([r.status, got], [204, [3, LEASE, 'order book: HTTP 422']])
})
Deno.test('Given events in a queue, When depth is asked, Then 200 with the count', async () => {
  const r = await handle(new Request(`${BASE}/depth?queue=a`), store({ depth: () => Promise.resolve(4) }))
  assertEquals([r.status, await r.json()], [200, { depth: 4 }])
})

// Edge cases
Deno.test('Given a lease that is not held, When acked, nacked or rejected, Then 409 and the event is left alone', async () => {
  const no = () => Promise.resolve(false)
  for (const path of ['ack', 'nack', 'reject']) {
    const r = await handle(post(path, { seq: 3, lease: LEASE, reason: 'x' }), store({ ack: no, nack: no, reject: no }))
    assertEquals([r.status, (await r.json()).error], [409, 'lease_not_held'])
  }
})
Deno.test('Given a bad body, Then 422 names the fields, and 400 for malformed JSON', async () => {
  const bad = async (path: string, body: unknown) => (await handle(post(path, body), store())).status
  assertEquals(await bad('publish', { queue: '', event }), 422)
  assertEquals(await bad('publish', { queue: 'a', event: { id: 'x', source: '/s' } }), 422)
  assertEquals(await bad('consume', { queues: [] }), 422)
  assertEquals(await bad('consume', { queues: Array(11).fill('a') }), 422)
  assertEquals(await bad('ack', { seq: 0, lease: LEASE }), 422)
  assertEquals(await bad('ack', { seq: 3, lease: 'nope' }), 422)
  assertEquals(await bad('nack', { seq: 3, lease: LEASE, requeue: 'yes' }), 422)
  assertEquals(await bad('nack', { seq: 3, lease: LEASE, delivery_failed: 'yes' }), 422)
  assertEquals(await bad('reject', { seq: 3, lease: LEASE }), 422)
  assertEquals(await bad('reject', { seq: 3, lease: LEASE, reason: 'x'.repeat(201) }), 422)
  assertEquals(await bad('publish', '{'), 400)
  assertEquals(await bad('publish', '[]'), 422)
  assertEquals((await handle(new Request(`${BASE}/depth`), store())).status, 422)
})
Deno.test('Given an event the queue refuses, When published, Then 422 and not 500', async () => {
  const refuse = () => Promise.reject(Object.assign(new Error('queue_publish 22023'), { code: '22023' }))
  assertEquals((await handle(post('publish', { queue: 'a', event }), store({ publish: refuse }))).status, 422)
})
Deno.test('Given a body over the limit, Then 413', async () => {
  const big = { queue: 'a', event: { ...event, data: 'x'.repeat(100_001) } }
  assertEquals((await handle(post('publish', big), store())).status, 413)
})
Deno.test('Given an unknown path or the wrong method, Then 404 or 405', async () => {
  assertEquals((await handle(post('purge', {}), store())).status, 404)
  assertEquals((await handle(new Request(`${BASE}/consume`), store())).status, 405)
  assertEquals((await handle(post('depth', {}), store())).status, 405)
})

// Isolation: the restaurant is the key's, and no request can name another
Deno.test('Given a key, Then every call carries that key\'s restaurant, whatever the request says', async () => {
  const calls: Record<string, unknown>[] = []
  const rpc = (_fn: string, args: Record<string, unknown>) => (calls.push(args), Promise.resolve(true))
  const s = queueStore(rpc, 'R1')
  await handle(post('publish', { queue: 'a', event, p_restaurant_id: 'R2' }), s)
  await handle(post('consume', { queues: ['a'], p_restaurant_id: 'R2' }), s)
  await handle(post('ack', { seq: 1, lease: LEASE, restaurant_id: 'R2' }), s)
  await handle(post('nack', { seq: 1, lease: LEASE, p_restaurant_id: 'R2' }), s)
  await handle(post('reject', { seq: 1, lease: LEASE, reason: 'x', p_restaurant_id: 'R2' }), s)
  assertEquals(calls.map(c => c.p_restaurant_id), Array(5).fill('R1'))
})

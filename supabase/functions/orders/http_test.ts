// Run: npx deno test supabase/functions/orders
import { assertEquals } from 'jsr:@std/assert@1'
import { fallbackOf, respond } from './http.ts'

const order = { id: 'o1', quantity: 5 }, line = { id: 'l1', quantity: 5 }

Deno.test('Given a new line was stored, Then 201 with the order total and the line (V1)', async () => {
  const r = respond({ status: 'created', order, line })
  assertEquals(r.status, 201)
  assertEquals(await r.json(), { id: 'o1', quantity: 5, line })
})
Deno.test('Given a replay of the same message key, Then 200 and the stored line, so a retrying reader is safe (V5)', () => {
  assertEquals(respond({ status: 'replayed', order, line }).status, 200)
})
Deno.test('Given the same key with different content, Then 409 Problem Details instead of silently rewriting history (V5, D4)', async () => {
  const r = respond({ status: 'conflict', order, line })
  assertEquals([r.status, r.headers.get('content-type')], [409, 'application/problem+json'])
  assertEquals((await r.json()).error, 'idempotency_conflict')
})
Deno.test('Given an adjustment with no open order, Then 409 no_open_order so the reader knows nothing changed (V9, D6)', async () => {
  const r = respond({ status: 'no_open_order', order: null, line: null })
  assertEquals([r.status, (await r.json()).error], [409, 'no_open_order'])
})
Deno.test('Given a delete was stored, Then 200 with the order and the line (spec v3 §6)', () => {
  assertEquals(respond({ status: 'created', order, line: { op: 'delete' } }).status, 200)
})
Deno.test('Given a note was stored, Then 201 with the unchanged total and the line (spec v3.3 M9, S3)', async () => {
  const r = respond({ status: 'created', order, line: { op: 'note', quantity: 0 } })
  assertEquals([r.status, (await r.json()).quantity], [201, 5])
})
Deno.test('Given a reduce for a day with no order went to a later open order, Then 201 and the answer names that order\'s day (9.1)', async () => {
  const later = { id: 'o2', delivery_date: '2030-07-03', quantity: 3 }
  const r = respond({ status: 'created', order: later, line: { op: 'reduce', quantity: -2 } })
  const body = await r.json()
  assertEquals([r.status, body.delivery_date, body.quantity], [201, '2030-07-03', 3])
})

// order-ledger 10.5: a fallback line says what was stored and what was asked
Deno.test('Given a set stored as its fallback add, Then 201 with line.op add and line.requested_op set, and the log names the fallback', async () => {
  const stored = { status: 'created' as const, order, line: { op: 'add', requested_op: 'set', quantity: 4 } }
  const r = respond(stored)
  assertEquals([r.status, (await r.json()).line.requested_op], [201, 'set'])
  assertEquals(fallbackOf(stored), 'add')
})
Deno.test('Given a line stored as asked, a replay, or an older line with no requested_op, Then no fallback is logged', () => {
  assertEquals(fallbackOf({ status: 'created', order, line: { op: 'set', requested_op: 'set' } }), undefined)
  assertEquals(fallbackOf({ status: 'replayed', order, line: { op: 'note', requested_op: 'reduce' } }), undefined)
  assertEquals(fallbackOf({ status: 'created', order, line: { op: 'add' } }), undefined)
  assertEquals(fallbackOf({ status: 'no_open_order', order: null, line: null }), undefined)
})

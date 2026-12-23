// order-ledger 11 (ADR-0039): the read's query rules, its database arguments and its answer.
// Run: deno test supabase/functions/orders
import { assertEquals } from 'jsr:@std/assert@1'
import { validateRead } from './validate.ts'
import { readArgs } from './read.ts'
import { listed } from './http.ts'

const q = (s: string) => new URLSearchParams(s)

// Main scenario
Deno.test('11.1: Given a customer and a day, Then the query is valid and goes to the key\'s restaurant', () => {
  const query = q('customer_id=zalo:42&from=2026-12-22')
  assertEquals(validateRead(query), {})
  assertEquals(readArgs(query, 'r1'),
    { p_restaurant_id: 'r1', p_customer_id: 'zalo:42', p_from: '2026-12-22', p_placed_before: null })
})
Deno.test('11.2: Given placed_before with an offset, Then the database gets the same instant', () => {
  const query = q('customer_id=zalo:42&from=2026-12-22&placed_before=2026-12-22T09:15:00%2B07:00')
  assertEquals(validateRead(query), {})
  assertEquals(readArgs(query, 'r1').p_placed_before, '2026-12-22T02:15:00.000Z')
})
Deno.test('restaurants 3.1: Given a restaurant in the query, Then it is never read', () => {
  assertEquals(readArgs(q('customer_id=zalo:42&from=2026-12-22&restaurant_id=r2'), 'r1').p_restaurant_id, 'r1')
})
Deno.test('11.1: Given orders, Then 200 with them under orders, never cached', async () => {
  const r = listed([{ id: 'o1', delivery_date: '2026-12-23', quantity: 4, portion_lines: 1 }])
  assertEquals([r.status, r.headers.get('cache-control')], [200, 'no-store'])
  assertEquals(await r.json(), { orders: [{ id: 'o1', delivery_date: '2026-12-23', quantity: 4, portion_lines: 1 }] })
})
Deno.test('11.4: Given no open order, Then 200 with an empty list', async () => {
  assertEquals(await listed([]).json(), { orders: [] })
})

// Error conditions: 11.5
Deno.test('11.5: Given no customer, or only spaces, Then customer_id is named', () => {
  assertEquals(Object.keys(validateRead(q('from=2026-12-22'))), ['customer_id'])
  assertEquals(Object.keys(validateRead(q('customer_id=%20&from=2026-12-22'))), ['customer_id'])
})
Deno.test('11.5: Given no day, a bad one or one that does not exist, Then from is named', () => {
  for (const from of ['', 'from=22-12-2026', 'from=2026-13-01', 'from=2026-02-30']) {
    assertEquals(Object.keys(validateRead(q(`customer_id=zalo:42&${from}`))), ['from'], from)
  }
})
Deno.test('11.5: Given a time with no offset, or a + that arrived as a space, Then placed_before is named', () => {
  for (const at of ['2026-12-22T09:15:00', '2026-12-22T09:15:00+07:00', 'yesterday']) {
    const query = q(`customer_id=zalo:42&from=2026-12-22&placed_before=${at}`) // the raw + decodes to a space
    assertEquals(Object.keys(validateRead(query)), ['placed_before'], at)
  }
})

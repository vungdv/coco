// Run: npx deno test supabase/functions/orders
import { assertEquals } from 'jsr:@std/assert@1'
import { validate } from './validate.ts'

const base = { customer_name: 'Honey', quantity: 2, delivery_date: '2026-11-23' }

Deno.test('Given a minimal valid order without placed_at, Then it passes (placed_at is optional, old callers keep working)', () => {
  assertEquals(validate(base), {})
})
Deno.test('Given placed_at with a +07:00 or Z offset, Then it passes', () => {
  assertEquals(validate({ ...base, placed_at: '2026-11-23T08:05:00+07:00' }), {})
  assertEquals(validate({ ...base, placed_at: '2026-11-23T01:05:00.123Z' }), {})
})
Deno.test('Given placed_at without an offset, Then 422 field error (would be read in the wrong zone)', () => {
  assertEquals(Object.keys(validate({ ...base, placed_at: '2026-11-23T08:05:00' })), ['placed_at'])
})
Deno.test('Given placed_at that is not a date-time, Then field error', () => {
  for (const placed_at of ['2026-11-23', 'yesterday', 1763859900, '2026-13-45T08:05:00Z']) {
    assertEquals(Object.keys(validate({ ...base, placed_at })), ['placed_at'])
  }
})
Deno.test('Given missing name, bad quantity and bad date, Then each field is reported (S21)', () => {
  assertEquals(Object.keys(validate({ quantity: 0, delivery_date: 'x' })).sort(), ['customer_name', 'delivery_date', 'quantity'])
})

// spec v2 §4: adjustments
Deno.test('Given a v1 body without op, Then it is an add and still valid (old callers keep working)', () => {
  assertEquals(validate({ ...base }), {})
})
Deno.test('Given reduce/set by customer_id only, Then valid (name only needed to create an order)', () => {
  assertEquals(validate({ op: 'reduce', quantity: 2, customer_id: 'zalo:1', delivery_date: '2026-11-23' }), {})
  assertEquals(validate({ op: 'set', quantity: 0, customer_name: 'Lan', delivery_date: '2026-11-23' }), {})
})
Deno.test('Given cancel without quantity, Then valid; with a quantity, Then field error (ambiguous intent)', () => {
  assertEquals(validate({ op: 'cancel', customer_name: 'Lan', delivery_date: '2026-11-23' }), {})
  assertEquals(Object.keys(validate({ op: 'cancel', quantity: 2, customer_name: 'Lan', delivery_date: '2026-11-23' })), ['quantity'])
})
Deno.test('Given reduce 0 or set -1, Then quantity error (reduce must remove something, set cannot go negative)', () => {
  assertEquals(Object.keys(validate({ ...base, op: 'reduce', quantity: 0 })), ['quantity'])
  assertEquals(Object.keys(validate({ ...base, op: 'set', quantity: -1 })), ['quantity'])
})
Deno.test('Given an unknown op, Then op error', () => {
  assertEquals(Object.keys(validate({ ...base, op: 'double' })), ['op'])
})
Deno.test('Given an add with only customer_id, Then customer_name is required (the kitchen needs a name to show)', () => {
  assertEquals(Object.keys(validate({ quantity: 1, customer_id: 'zalo:1', delivery_date: '2026-11-23' })), ['customer_name'])
})
Deno.test('Given a reduce with neither name nor id, Then customer_name error', () => {
  assertEquals(Object.keys(validate({ op: 'reduce', quantity: 1, delivery_date: '2026-11-23' })), ['customer_name'])
})

// spec v3 §6: delete
Deno.test('Given delete without a quantity, Then valid; with one, a field error, so a delete is never a partial change', () => {
  const del = { op: 'delete', customer_id: 'zalo:1', delivery_date: '2026-11-28' }
  assertEquals(validate(del), {})
  assertEquals(Object.keys(validate({ ...del, quantity: 1 })), ['quantity'])
})

// spec v3.3 M8, E15: note
const note = { op: 'note', customer_id: 'zalo:1', delivery_date: '2026-12-02', message: 'Nhớ để ít cơm nhé' }
Deno.test('Given a note with a message and a customer by id or name, Then valid (M8)', () => {
  assertEquals(validate(note), {})
  assertEquals(validate({ ...note, customer_id: undefined, customer_name: 'Lan' }), {})
})
Deno.test('Given a note with a quantity, Then a field error, so a note can never change portions (E15, S10)', () => {
  assertEquals(Object.keys(validate({ ...note, quantity: 0 })), ['quantity'])
  assertEquals(Object.keys(validate({ ...note, quantity: 2 })), ['quantity'])
})
Deno.test('Given a note with a missing, empty or blank message, Then a message error: there is nothing to save (E15, S10)', () => {
  for (const message of [undefined, '', '  \n ']) assertEquals(Object.keys(validate({ ...note, message })), ['message'])
})
Deno.test('Given a note over 2000 characters, Then a message error (E15)', () => {
  assertEquals(validate({ ...note, message: 'a'.repeat(2000) }), {})
  assertEquals(Object.keys(validate({ ...note, message: 'a'.repeat(2001) })), ['message'])
})
// order-ledger 4.4: Zalo intake sends a message it cannot read as a clear order as a note that opens the order
Deno.test('Given a note with note_opens_order true and a name, Then valid, so the message is not refused', () => {
  assertEquals(validate({ ...note, message: 'cảm ơn bếp', customer_name: 'Lan', note_opens_order: true }), {})
  assertEquals(validate({ ...note, message: 'x', note_opens_order: false }), {})
})
Deno.test('Given an opening note with only customer_id, Then customer_name is required (the order it opens shows a name)', () => {
  assertEquals(Object.keys(validate({ op: 'note', message: 'x', customer_id: 'zalo:1', delivery_date: '2026-11-23', note_opens_order: true })), ['customer_name'])
})
Deno.test('Given note_opens_order on another op or not a boolean, Then a note_opens_order error', () => {
  assertEquals(Object.keys(validate({ ...base, note_opens_order: true })), ['note_opens_order'])
  assertEquals(Object.keys(validate({ ...note, message: 'x', note_opens_order: 'yes' })), ['note_opens_order'])
})
Deno.test('Given next_open_order that is not a boolean, Then a next_open_order error (order-ledger 9.1)', () => {
  assertEquals(validate({ ...note, message: 'x', next_open_order: true }), {})
  assertEquals(Object.keys(validate({ ...note, message: 'x', next_open_order: 'yes' })), ['next_open_order'])
})

// order-ledger 10: a fallback for when nothing is open (on_no_open_order)
const day = { customer_name: 'Lan', customer_id: 'zalo:1', delivery_date: '2026-12-18' }
Deno.test('Given a set of 1 or more with on_no_open_order add, Then valid, so a spoken total opens an order in one request (10.1)', () => {
  assertEquals(validate({ ...day, op: 'set', quantity: 4, on_no_open_order: 'add' }), {})
})
Deno.test('Given a reduce, set or cancel with words and on_no_open_order note, Then valid, so a Zalo change reaches the kitchen in one request (10.2)', () => {
  assertEquals(validate({ ...day, op: 'reduce', quantity: 1, message: 'bớt 1 phần', on_no_open_order: 'note' }), {})
  assertEquals(validate({ ...day, op: 'set', quantity: 0, message: 'chốt 0 phần', on_no_open_order: 'note' }), {})
  assertEquals(validate({ ...day, op: 'cancel', message: 'hủy đơn', on_no_open_order: 'note' }), {})
})
Deno.test('Given on_no_open_order add on anything but a set of 1 or more, Then an on_no_open_order error, so no order of 0 is opened (10.7)', () => {
  assertEquals(Object.keys(validate({ ...day, op: 'set', quantity: 0, on_no_open_order: 'add' })), ['on_no_open_order'])
  assertEquals(Object.keys(validate({ ...day, op: 'reduce', quantity: 1, on_no_open_order: 'add' })), ['on_no_open_order'])
  assertEquals(Object.keys(validate({ ...day, op: 'add', quantity: 1, on_no_open_order: 'add' })), ['on_no_open_order'])
})
Deno.test('Given on_no_open_order note on add, delete or note, Then an on_no_open_order error (10.7)', () => {
  assertEquals(Object.keys(validate({ ...day, op: 'add', quantity: 1, message: 'x', on_no_open_order: 'note' })), ['on_no_open_order'])
  assertEquals(Object.keys(validate({ ...day, op: 'delete', message: 'x', on_no_open_order: 'note' })), ['on_no_open_order'])
  assertEquals(Object.keys(validate({ ...day, op: 'note', message: 'x', on_no_open_order: 'note' })), ['on_no_open_order'])
})
Deno.test('Given on_no_open_order note with no words, Then a message error, since a note needs words (10.7)', () => {
  assertEquals(Object.keys(validate({ ...day, op: 'cancel', on_no_open_order: 'note' })), ['message'])
  assertEquals(Object.keys(validate({ ...day, op: 'cancel', message: '  ', on_no_open_order: 'note' })), ['message'])
})
Deno.test('Given a fallback without a customer name, Then a customer_name error, since it may open an order (10.7)', () => {
  const { customer_name: _, ...byId } = day
  assertEquals(Object.keys(validate({ ...byId, op: 'set', quantity: 2, on_no_open_order: 'add' })), ['customer_name'])
  assertEquals(Object.keys(validate({ ...byId, op: 'cancel', message: 'hủy', on_no_open_order: 'note' })), ['customer_name'])
})
Deno.test('Given on_no_open_order that is not add or note, Then an on_no_open_order error (10.7)', () => {
  for (const v of ['order', 'ADD', true, null, 1]) {
    assertEquals(Object.keys(validate({ ...day, op: 'set', quantity: 2, message: 'x', on_no_open_order: v })), ['on_no_open_order'])
  }
})

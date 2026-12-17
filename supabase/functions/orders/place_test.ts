// Run: npx deno test supabase/functions/orders
import { assertEquals } from 'jsr:@std/assert@1'
import { placeArgs } from './place.ts'

const R1 = '00000000-0000-0000-0000-000000000001', R2 = '00000000-0000-0000-0000-000000000002'
const base = { customer_name: ' Lan ', quantity: 2, delivery_date: '2030-06-01' }

Deno.test('Given a key of one restaurant, When a line is sent, Then it is placed in that restaurant (restaurants 3.1)', () => {
  assertEquals(placeArgs(base, R1).p_restaurant_id, R1)
})
Deno.test('Given a body naming another restaurant, Then it is ignored and the key decides, so a key never reaches another restaurant (restaurants 3.1)', () => {
  for (const restaurant_id of [R2, null, 42]) {
    const args = placeArgs({ ...base, restaurant_id, p_restaurant_id: R2 }, R1)
    assertEquals(args.p_restaurant_id, R1)
    assertEquals(Object.values(args).includes(R2), false)
  }
})
Deno.test('Given a minimal add, Then the defaults of the Order API apply and the name is trimmed', () => {
  assertEquals(placeArgs(base, R1), {
    p_delivery_date: '2030-06-01', p_op: 'add', p_quantity: 2, p_customer_name: 'Lan', p_customer_id: null,
    p_source: 'api', p_external_id: null, p_message: '', p_placed_at: null, p_restaurant_id: R1,
    p_nearest_open: false, p_note_opens: false, p_on_no_open: null,
  })
})
Deno.test('Given placed_at with an offset, Then it is sent as UTC (order-ledger 1.7)', () => {
  assertEquals(placeArgs({ ...base, placed_at: '2030-06-01T08:05:00+07:00' }, R1).p_placed_at, '2030-06-01T01:05:00.000Z')
})
Deno.test('Given note_opens_order true, Then the ledger may open an order for the note; absent or any other value, Then not (order-ledger 4.4)', () => {
  assertEquals(placeArgs({ ...base, op: 'note', note_opens_order: true }, R1).p_note_opens, true)
  for (const v of [undefined, false, 'true', 1]) assertEquals(placeArgs({ ...base, note_opens_order: v }, R1).p_note_opens, false)
})
Deno.test('Given next_open_order true, Then the ledger is asked to redirect; absent or any other value, Then not (order-ledger 9.1, voice-commands 3.2)', () => {
  assertEquals(placeArgs({ ...base, next_open_order: true }, R1).p_nearest_open, true)
  for (const v of [undefined, false, 'true', 1]) assertEquals(placeArgs({ ...base, next_open_order: v }, R1).p_nearest_open, false)
})
Deno.test('Given on_no_open_order add or note, Then the ledger gets that fallback; absent or any other value, Then none (order-ledger 10)', () => {
  assertEquals(placeArgs({ ...base, op: 'set', on_no_open_order: 'add' }, R1).p_on_no_open, 'add')
  assertEquals(placeArgs({ ...base, op: 'cancel', on_no_open_order: 'note' }, R1).p_on_no_open, 'note')
  for (const v of [undefined, null, 'order', true]) assertEquals(placeArgs({ ...base, on_no_open_order: v }, R1).p_on_no_open, null)
})

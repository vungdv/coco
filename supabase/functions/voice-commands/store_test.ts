// Run: npx deno test supabase/functions
import { assertEquals } from 'jsr:@std/assert@1'
import { handle } from './handler.ts'
import { commandStore, type Rpc } from './store.ts'

const ID = '11111111-2222-3333-4444-555555555555'
const R1 = '00000000-0000-0000-0000-000000000001'
const R2 = '00000000-0000-0000-0000-000000000002'
const done = { op: 'set', order_id: 'o1', customer_name: 'Lê Hương', quantity: 4, delta: -3 }

function recorder(answer: unknown = null) {
  const calls: [string, Record<string, unknown>][] = []
  const rpc: Rpc = (fn, args) => { calls.push([fn, args]); return Promise.resolve(answer) }
  return { rpc, calls }
}

// Main scenarios
Deno.test('Given a key of restaurant 1, When the Assistant claims, Then only restaurant 1\'s queue is asked (3.2)', async () => {
  const { rpc, calls } = recorder()
  await handle(new Request('http://x/voice-commands/claim', { method: 'POST' }), commandStore(rpc, R1))
  assertEquals(calls, [['claim_voice_command', { p_restaurant_id: R1 }]])
})
Deno.test('Given a key of restaurant 1, When the Assistant reports an outcome, Then it is recorded for restaurant 1', async () => {
  const { rpc, calls } = recorder({ id: ID })
  const r = await handle(new Request(`http://x/voice-commands/${ID}`,
    { method: 'PATCH', body: JSON.stringify({ status: 'done', result: done }) }), commandStore(rpc, R1))
  assertEquals([r.status, calls], [200, [['finish_voice_command',
    { p_id: ID, p_status: 'done', p_result: done, p_restaurant_id: R1 }]]])
})

// Edge cases
Deno.test('Given a body naming another restaurant, Then the key\'s restaurant is still used (3.1)', async () => {
  const { rpc, calls } = recorder({ id: ID })
  const result = { ...done, restaurant_id: R2 }
  await handle(new Request(`http://x/voice-commands/${ID}?restaurant_id=${R2}`,
    { method: 'PATCH', body: JSON.stringify({ status: 'done', result, restaurant_id: R2 }) }), commandStore(rpc, R1))
  assertEquals(calls[0][1].p_restaurant_id, R1)
})
Deno.test('Given another restaurant\'s command, When the database finds none of ours, Then 409 as for one not processing (1.2)', async () => {
  const { rpc } = recorder(null)
  const r = await handle(new Request(`http://x/voice-commands/${ID}`,
    { method: 'PATCH', body: JSON.stringify({ status: 'done', result: done }) }), commandStore(rpc, R1))
  assertEquals([r.status, (await r.json()).error], [409, 'not_processing'])
})

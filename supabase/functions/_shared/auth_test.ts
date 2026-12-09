// The API key check (order-ledger 8.1–8.3, restaurants 3.1). The database is faked at the supabase-js boundary.
import { assertEquals } from 'jsr:@std/assert@1'
import type { SupabaseClient } from 'npm:@supabase/supabase-js@2'
import { apiKeyAuth } from './auth.ts'

const R2 = '00000000-0000-0000-0000-000000000002'
async function sha256(s: string) {
  const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s))
  return [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('')
}
async function fakeDb(keys: Record<string, Record<string, unknown>>) {
  const byHash: Record<string, Record<string, unknown>> = {}
  for (const [secret, row] of Object.entries(keys)) byHash[await sha256(secret)] = row
  return {
    from: () => ({ select: () => ({ eq: (_col: string, hash: string) => ({
      maybeSingle: () => Promise.resolve({ data: byHash[hash] ?? null, error: null }),
    }) }) }),
  } as unknown as SupabaseClient
}
const call = (key?: string) => new Request('http://x/functions/v1/orders', { method: 'POST', headers: key ? { 'x-api-key': key } : {} })

Deno.test('Given a valid key, When a call arrives, Then the check yields the key and its restaurant (restaurants 3.1)', async () => {
  const auth = apiKeyAuth(await fakeDb({ 'secret-2': { id: 'k2', revoked_at: null, restaurant_id: R2 } }), 60)
  assertEquals(await auth(call('secret-2')), { keyId: 'k2', restaurantId: R2 })
})
Deno.test('Given no, an unknown or a revoked key, Then 401 Problem Details, so nothing is stored (order-ledger 8.1, 8.2)', async () => {
  const auth = apiKeyAuth(await fakeDb({ revoked: { id: 'k3', revoked_at: '2026-12-01T00:00:00Z', restaurant_id: R2 } }), 60)
  for (const key of [undefined, 'unknown', 'revoked']) {
    const r = await auth(call(key)) as Response
    assertEquals([r.status, r.headers.get('content-type')], [401, 'application/problem+json'])
  }
})
Deno.test('Given a key over its rate limit, Then 429 with Retry-After (order-ledger 8.3)', async () => {
  const auth = apiKeyAuth(await fakeDb({ k: { id: 'k1', revoked_at: null, restaurant_id: R2 } }), 2)
  await auth(call('k')); await auth(call('k'))
  const r = await auth(call('k')) as Response
  assertEquals([r.status, r.headers.get('retry-after')], [429, '60'])
})

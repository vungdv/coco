// Run: npx deno test supabase/functions
import { assertEquals } from 'jsr:@std/assert@1'
import { handle, type LoginQrStore, QR_MAX_BYTES } from './handler.ts'
import { loginQrStore } from './store.ts'

const URL_QR = 'http://x/zalo-login/qr'
const IMAGE = 'data:image/png;base64,iVBORw0KGgo='
const body = { image: IMAGE, captured_at: '2030-01-01T10:00:00+07:00', expires_at: '2030-01-01T10:01:30+07:00' }

const store = (over: Partial<LoginQrStore> = {}): LoginQrStore => ({
  put: () => Promise.resolve(),
  clear: () => Promise.resolve(),
  ...over,
})
const put = (b: unknown) => new Request(URL_QR, { method: 'PUT', body: typeof b === 'string' ? b : JSON.stringify(b) })

// Main scenarios
Deno.test('Given a code, When put, Then 204 and the store gets it as sent', async () => {
  let got: unknown[] = []
  const r = await handle(put(body), store({ put: (...a) => (got = a, Promise.resolve()) }))
  assertEquals([r.status, got], [204, [IMAGE, body.captured_at, body.expires_at]])
})
Deno.test('Given a stored code, When deleted, Then 204, and again when there is none', async () => {
  let n = 0
  const s = store({ clear: () => (n++, Promise.resolve()) })
  for (let i = 0; i < 2; i++) assertEquals((await handle(new Request(URL_QR, { method: 'DELETE' }), s)).status, 204)
  assertEquals(n, 2)
})

// Edge cases
Deno.test('Given a body that is not JSON, Then 400', async () => {
  assertEquals((await handle(put('{'), store())).status, 400)
})
Deno.test('Given an image that is not a PNG data URL, or not base64, Then 422 naming image', async () => {
  for (const image of ['http://x/a.png', 'data:image/jpeg;base64,AAAA', 'data:image/png;base64,<script>', 'data:image/png;base64,', 7]) {
    const r = await handle(put({ ...body, image }), store())
    assertEquals(r.status, 422)
    assertEquals(Object.keys((await r.json()).fields), ['image'])
  }
})
Deno.test('Given an image over the limit, Then 413 and nothing is stored', async () => {
  let called = false
  const image = 'data:image/png;base64,' + 'A'.repeat(QR_MAX_BYTES)
  const r = await handle(put({ ...body, image }), store({ put: () => (called = true, Promise.resolve()) }))
  assertEquals([r.status, called], [413, false])
})
Deno.test('Given a time with no zone, or an expiry not after the capture, Then 422', async () => {
  const cases = [{ captured_at: '2030-01-01T10:00:00' }, { expires_at: 'soon' }, { expires_at: body.captured_at }]
  for (const c of cases) assertEquals((await handle(put({ ...body, ...c }), store())).status, 422)
})
Deno.test('Given another path or method, Then 404 or 405', async () => {
  assertEquals((await handle(new Request('http://x/zalo-login/other', { method: 'PUT' }), store())).status, 404)
  const r = await handle(new Request(URL_QR, { method: 'POST' }), store())
  assertEquals([r.status, r.headers.get('allow')], [405, 'PUT, DELETE'])
})

// The restaurant comes from the key
Deno.test('Given a restaurant from the key, Then the store names it and the body cannot', async () => {
  const calls: [string, Record<string, unknown>][] = []
  const s = loginQrStore((fn, args) => (calls.push([fn, args]), Promise.resolve(null)), 'r-key')
  await handle(put({ ...body, restaurant_id: 'r-other' }), s)
  await handle(new Request(URL_QR, { method: 'DELETE' }), s)
  assertEquals(calls.map(([fn, a]) => [fn, a.p_restaurant_id]), [['zalo_login_qr_put', 'r-key'], ['zalo_login_qr_clear', 'r-key']])
})

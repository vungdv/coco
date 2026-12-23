// Order API for other systems (docs/specs/order-ledger, contract: openapi.yaml): POST adds a line, GET reads one
// customer's open orders. Auth: x-api-key (SHA-256 compared against api_keys); both count against the key's rate limit.
// One structured log line per request, with the caller's W3C trace id (Q-MNT-1).
import { createClient } from 'npm:@supabase/supabase-js@2'
import { apiKeyAuth, type KeyAuth } from '../_shared/auth.ts'
import { logRequest, traceOf } from '../_shared/trace.ts'
import { validate, validateRead } from './validate.ts'
import { placeArgs } from './place.ts'
import { readArgs } from './read.ts'
import { fallbackOf, listed, problem, respond, type PlaceResult } from './http.ts'

const db = createClient(Deno.env.get('SUPABASE_URL')!, Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!)
const authenticate = apiKeyAuth(db, 60)

Deno.serve(async (req) => {
  const trace = traceOf(req), started = Date.now()
  const log: Log = {}
  let res: Response
  try {
    res = await handle(req, log)
  } catch (e) {
    log.error = e instanceof Error ? e.message : String(e)
    res = problem(500, 'Internal Server Error')
  }
  logRequest('order_api', req, res.status, started, trace, log)
  return res
})

type Log = { op?: string; error?: string; fallback?: string }

async function handle(req: Request, log: Log): Promise<Response> {
  if (req.method !== 'POST' && req.method !== 'GET') return problem(405, 'Method Not Allowed', {}, { allow: 'GET, POST' })

  const auth = await authenticate(req)
  if (auth instanceof Response) return auth
  return req.method === 'GET' ? await read(req, auth, log) : await write(req, auth, log)
}

// order-ledger 11 (ADR-0039): the customer's open orders from a day on, as of placed_before when given. The log line
// holds no customer id (Q-SEC-4).
async function read(req: Request, auth: KeyAuth, log: Log): Promise<Response> {
  log.op = 'read'
  const query = new URL(req.url).searchParams
  const fields = validateRead(query)
  if (Object.keys(fields).length) return problem(422, 'Validation failed', { error: 'validation_failed', fields })
  const { data, error } = await db.rpc('customer_open_orders', readArgs(query, auth.restaurantId))
  if (error) { log.error = `customer_open_orders ${error.code}`; return problem(500, 'Internal Server Error') }
  await touch(auth)
  return listed(data)
}

async function write(req: Request, auth: KeyAuth, log: Log): Promise<Response> {
  let body: Record<string, unknown>
  try { body = await req.json() } catch { return problem(400, 'Malformed JSON') }
  const fields = validate(body ?? {})
  if (Object.keys(fields).length) return problem(422, 'Validation failed', { error: 'validation_failed', fields })
  log.op = (body.op as string | undefined) ?? 'add'

  // All writes go through one transactional DB function (order-ledger design): lock, find/create the open order,
  // append a line, in the key's restaurant.
  const { data, error } = await db.rpc('place_order_line', placeArgs(body, auth.restaurantId))
  if (error) { log.error = `place_order_line ${error.code}`; return problem(500, 'Internal Server Error') }
  await touch(auth)
  const result = data as PlaceResult
  if (result.status !== 'created' && result.status !== 'replayed') log.error = result.status
  log.fallback = fallbackOf(result)
  return respond(result)
}

async function touch(auth: KeyAuth) {
  await db.from('api_keys').update({ last_used_at: new Date().toISOString() }).eq('id', auth.keyId)
}

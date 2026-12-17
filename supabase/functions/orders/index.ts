// Order API for other systems (docs/specs/order-ledger, contract: openapi.yaml). Auth: x-api-key (SHA-256 compared
// against api_keys). One structured log line per request, with the caller's W3C trace id (Q-MNT-1).
import { createClient } from 'npm:@supabase/supabase-js@2'
import { apiKeyAuth } from '../_shared/auth.ts'
import { logRequest, traceOf } from '../_shared/trace.ts'
import { validate } from './validate.ts'
import { placeArgs } from './place.ts'
import { fallbackOf, problem, respond, type PlaceResult } from './http.ts'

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
  if (req.method !== 'POST') return problem(405, 'Method Not Allowed', {}, { allow: 'POST' })

  const auth = await authenticate(req)
  if (auth instanceof Response) return auth

  let body: Record<string, unknown>
  try { body = await req.json() } catch { return problem(400, 'Malformed JSON') }
  const fields = validate(body ?? {})
  if (Object.keys(fields).length) return problem(422, 'Validation failed', { error: 'validation_failed', fields })
  log.op = (body.op as string | undefined) ?? 'add'

  // All writes go through one transactional DB function (order-ledger design): lock, find/create the open order,
  // append a line, in the key's restaurant.
  const { data, error } = await db.rpc('place_order_line', placeArgs(body, auth.restaurantId))
  if (error) { log.error = `place_order_line ${error.code}`; return problem(500, 'Internal Server Error') }
  await db.from('api_keys').update({ last_used_at: new Date().toISOString() }).eq('id', auth.keyId)
  const result = data as PlaceResult
  if (result.status !== 'created' && result.status !== 'replayed') log.error = result.status
  log.fallback = fallbackOf(result)
  return respond(result)
}

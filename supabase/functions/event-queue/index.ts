// Event Queue API for the Assistant, the Zalo reader and Prometheus (contract: openapi.yaml). Auth: x-api-key.
import { createClient } from 'npm:@supabase/supabase-js@2'
import { apiKeyAuth } from '../_shared/auth.ts'
import { logRequest, traceOf } from '../_shared/trace.ts'
import { respond } from './respond.ts'

const db = createClient(Deno.env.get('SUPABASE_URL')!, Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!)
const authenticate = apiKeyAuth(db, 600) // the runner asks once a second, and acks each event

async function rpc(fn: string, args: Record<string, unknown>) {
  const { data, error } = await db.rpc(fn, args)
  if (error) throw Object.assign(new Error(`${fn} ${error.code}`), { code: error.code })
  return data
}

Deno.serve(async (req) => {
  const trace = traceOf(req), started = Date.now()
  const { res, error } = await respond(req, authenticate, rpc)
  if (res.status !== 204) logRequest('event_queue_api', req, res.status, started, trace, { error }) // idle polls would drown the log
  return res
})

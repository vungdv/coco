// HTTP mapping for the Order API (RFC 9457 problems; docs/specs/order-ledger, contract: openapi.yaml). Pure: unit tested.
import { json, problem } from '../_shared/problem.ts'
export { problem }

export type PlaceResult = { status: 'created' | 'replayed' | 'conflict' | 'no_open_order'; order: Record<string, unknown> | null; line: Record<string, unknown> | null }

/** The fallback a new line was stored as (order-ledger 10.5): its op when it differs from the op asked, for the log. */
export function fallbackOf({ status, line }: PlaceResult): string | undefined {
  const op = line?.op, asked = line?.requested_op
  return status === 'created' && typeof op === 'string' && typeof asked === 'string' && op !== asked ? op : undefined
}

/** Map the DB outcome to HTTP (spec v2 §4): 201 new line, 200 replay, 409 idempotency conflict / nothing to adjust. */
export function respond({ status, order, line }: PlaceResult): Response {
  if (status === 'conflict') return problem(409, 'Conflict', {
    error: 'idempotency_conflict', detail: 'external_id was already used with different content', order, line })
  if (status === 'no_open_order') return problem(409, 'Conflict', {
    error: 'no_open_order', detail: 'this customer has no open order for that delivery_date to adjust' })
  // spec v3 §6: a delete answers 200, because the order it returns is gone from the list
  return json(status === 'created' && line?.op !== 'delete' ? 201 : 200, { ...order, line })
}

/** A read's answer (order-ledger 11.1): the orders under `orders`, never cached, because it is one customer's and one
 *  key's, and the next write changes it. */
export function listed(orders: unknown): Response {
  const r = json(200, { orders: Array.isArray(orders) ? orders : [] })
  r.headers.set('cache-control', 'no-store')
  return r
}

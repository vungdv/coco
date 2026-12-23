// Request validation for the Order API (v1 S21, spec v2 §4, spec v3 §6, spec v3.3 M8). Pure: no I/O, so it can be unit tested.

// RFC 3339 date-time with an explicit offset; a zone-less time would be read in the server's zone.
const DATE_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/i

export const OPS = ['add', 'reduce', 'set', 'cancel', 'delete', 'note'] as const
export type Op = typeof OPS[number]
// order-ledger 10: what the ledger stores instead of a reduce, set or cancel when nothing is open, by the op it stores
export const FALLBACKS = ['add', 'note'] as const
const NOTE_FALLBACK_OPS: readonly unknown[] = ['reduce', 'set', 'cancel']

export function validate(b: Record<string, unknown>) {
  const f: Record<string, string> = {}
  const op = b.op ?? 'add'
  if (!OPS.includes(op as Op)) f.op = `must be one of ${OPS.join(', ')}`
  const hasName = typeof b.customer_name === 'string' && !!b.customer_name.trim()
  if (b.customer_name !== undefined && !hasName) f.customer_name = 'must be a non-empty string'
  if (b.customer_id !== undefined && (typeof b.customer_id !== 'string' || !b.customer_id.trim())) f.customer_id = 'must be a non-empty string'
  const opens = b.note_opens_order === true // order-ledger 4.4: an opening note may create the order, which needs a name
  const fallback = b.on_no_open_order // order-ledger 10.7: either fallback may create the order, which needs a name
  if ((op === 'add' || opens || fallback !== undefined) && !hasName) f.customer_name = 'required'
  else if (!hasName && b.customer_id === undefined) f.customer_name = 'customer_name or customer_id is required'
  const q = b.quantity as number
  if (op === 'cancel' || op === 'delete' || op === 'note') {
    if (b.quantity !== undefined && b.quantity !== null) f.quantity = `must be omitted for ${op}`
  }
  else if (op === 'set') { if (!Number.isInteger(q) || q < 0) f.quantity = 'must be a non-negative integer' }
  else if (!Number.isInteger(q) || q <= 0) f.quantity = 'must be a positive integer'
  if (typeof b.delivery_date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(b.delivery_date) ||
      Number.isNaN(Date.parse(b.delivery_date))) f.delivery_date = 'must be YYYY-MM-DD'
  if (b.message !== undefined && (typeof b.message !== 'string' || b.message.length > 2000)) f.message = 'max 2000 characters'
  else if (op === 'note' && !(b.message as string | undefined)?.trim()) f.message = 'required for note' // E15
  else if (fallback === 'note' && !(b.message as string | undefined)?.trim()) f.message = 'required with on_no_open_order note'
  if (b.external_id !== undefined && b.external_id !== null && typeof b.external_id !== 'string') f.external_id = 'must be a string'
  if (b.source !== undefined && (typeof b.source !== 'string' || !b.source)) f.source = 'must be a non-empty string'
  if (b.next_open_order !== undefined && typeof b.next_open_order !== 'boolean') f.next_open_order = 'must be a boolean'
  if (b.note_opens_order !== undefined && typeof b.note_opens_order !== 'boolean') f.note_opens_order = 'must be a boolean'
  else if (opens && op !== 'note') f.note_opens_order = 'only for note'
  if (fallback !== undefined && !FALLBACKS.includes(fallback as typeof FALLBACKS[number])) {
    f.on_no_open_order = `must be one of ${FALLBACKS.join(', ')}`
  } else if (fallback === 'add' && !(op === 'set' && Number.isInteger(q) && q > 0)) {
    f.on_no_open_order = 'add only for a set of 1 or more'
  } else if (fallback === 'note' && !NOTE_FALLBACK_OPS.includes(op)) {
    f.on_no_open_order = 'note only for reduce, set or cancel'
  }
  if (b.placed_at !== undefined && (typeof b.placed_at !== 'string' || !DATE_TIME.test(b.placed_at) ||
      Number.isNaN(Date.parse(b.placed_at)))) f.placed_at = 'must be an RFC 3339 date-time with offset'
  return f
}

/** A calendar day, YYYY-MM-DD, that exists: "2030-02-30" is refused here, not by the database. */
const isDay = (s: string) => /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(s)) &&
  new Date(s).toISOString().slice(0, 10) === s

/** The query of a read of one customer's open orders (order-ledger 11.5). Each bad parameter is named, as for a write. */
export function validateRead(q: URLSearchParams) {
  const f: Record<string, string> = {}
  if (!q.get('customer_id')?.trim()) f.customer_id = 'required'
  const from = q.get('from')
  if (from === null || !isDay(from)) f.from = 'must be YYYY-MM-DD'
  const before = q.get('placed_before')
  // a '+' left unencoded in the offset reads as a space, so it is refused here rather than read in another zone
  if (before !== null && (!DATE_TIME.test(before) || Number.isNaN(Date.parse(before)))) {
    f.placed_before = 'must be an RFC 3339 date-time with offset'
  }
  return f
}

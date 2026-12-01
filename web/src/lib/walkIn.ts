// The walk-in form flow (spec v3.2 §4): which dialog is open, and saving it. Pure, unit tested.
import { cleanName, findMatches } from './nameMatch'
import { normalize, retry, type Order, type OrderRepo } from './orders'
import type { RowResult } from './rowCommands'

export interface AddCommand { date: string; name: string; quantity: number; commandId: string }
/** What add_order answers (A2). */
export interface AddResult {
  status: 'created' | 'replayed' | 'conflict' | 'exists'
  order: { id: string; customer_name: string; quantity: number } | null
  line: { quantity: number } | null
}
export type Existing = Pick<Order, 'id' | 'customer_name' | 'quantity' | 'delivery_date' | 'delivered'>

export type WalkInStep =
  | { kind: 'new'; name: string }
  | { kind: 'confirm'; order: Existing } // N2
  | { kind: 'pick'; orders: Existing[] } // N5
  | { kind: 'edit'; order: Existing }    // N3

export interface WalkInState {
  step: WalkInStep
  date: string // the date on screen when the chef started talking
  saving: boolean
  error: 'network' | 'conflict' | 'not_open' | null // U4: shown in the open form
}

export function createWalkIn(
  repo: Pick<OrderRepo, 'add' | 'apply'>,
  getOrders: () => Order[],
  onChange: (state: WalkInState | null) => void,
  onSaved: (result: RowResult) => void,
  opts: { now?: () => number; newId?: () => string; tries?: number; backoffMs?: number } = {},
) {
  const now = opts.now ?? (() => Date.now())
  const newId = opts.newId ?? (() => crypto.randomUUID())
  let state: WalkInState | null = null
  let last: { content: string; id: string } | null = null
  let session = 0 // a save that finishes after its dialog was replaced must not touch the new one

  const set = (next: WalkInState | null) => { state = next; onChange(state) }
  const show = (step: WalkInStep, date: string) => set({ step, date, saving: false, error: null })
  const ask = (matches: Existing[], date: string) =>
    show(matches.length === 1 ? { kind: 'confirm', order: matches[0] } : { kind: 'pick', orders: matches }, date)

  /** U2: the same content reuses its id, so a repeat replays; changed content is a new command. */
  const commandId = (content: string) => (last?.content === content ? last : (last = { content, id: newId() })).id

  function close() { session++; last = null; set(null) }

  /** G2, N1, N2, N5. */
  function open(heard: string, date: string) {
    const name = cleanName(heard)
    if (!name) return
    session++
    last = null
    const matches = findMatches(getOrders(), name)
    if (matches.length) ask(matches, date)
    else show({ kind: 'new', name }, date)
  }

  /** N3: Đúng, or one picked from the list. */
  function choose(order: Existing) { if (state) show({ kind: 'edit', order }, state.date) }

  function saved(id: string, order: { id: string; customer_name: string; quantity: number }, delta: number) {
    const at = now()
    onSaved({ id, orderId: order.id, name: order.customer_name, op: 'set', state: 'done',
      total: order.quantity, delta, at: new Date(at).toISOString(), doneAt: at })
  }

  async function send<T>(call: () => Promise<T>): Promise<{ mine: boolean; answer: T | null }> {
    const mine = session
    set({ ...state!, saving: true, error: null })
    try {
      const answer = await retry(call, opts.tries ?? 3, opts.backoffMs ?? 400)
      return { mine: mine === session, answer }
    } catch {
      return { mine: mine === session, answer: null }
    }
  }
  const fail = (error: NonNullable<WalkInState['error']>) => set({ ...state!, saving: false, error })

  /** F3, F4, F5, U3. */
  async function saveNew(rawName: string, quantity: number) {
    if (!state || state.saving || state.step.kind !== 'new') return
    const name = cleanName(rawName)
    if (!name) return
    const date = state.date
    const matches = findMatches(getOrders(), name).filter(o => o.delivery_date === date)
    if (matches.length) return ask(matches, date)
    const id = commandId(JSON.stringify([date, name, quantity]))
    const { mine, answer } = await send(() => repo.add({ date, name, quantity, commandId: id }))
    // a save that landed is reported even if its dialog is gone
    const landed = answer && (answer.status === 'created' || answer.status === 'replayed') && answer.order
    if (landed) saved(id, answer.order!, 0) // a new order has no "was N"
    if (!mine) return
    if (landed) close()
    else if (answer?.status === 'exists' && answer.order) ask([{ ...answer.order, delivery_date: date, delivered: false }], date)
    else fail(answer?.status === 'conflict' ? 'conflict' : 'network')
  }

  /** N3: set the existing order to `quantity`, like v4 Sửa. */
  async function saveEdit(quantity: number) {
    if (!state || state.saving || state.step.kind !== 'edit') return
    const order = state.step.order
    const id = commandId(JSON.stringify([order.id, quantity]))
    const { mine, answer } = await send(() => repo.apply({ orderId: order.id, op: 'set', quantity, commandId: id }))
    const landed = answer && (answer.status === 'created' || answer.status === 'replayed')
    if (landed) saved(id, { ...order, quantity: answer.order?.quantity ?? quantity }, answer.line?.quantity ?? 0)
    if (!mine) return
    if (landed) close()
    else fail(!answer ? 'network' : answer.status === 'conflict' ? 'conflict' : 'not_open')
  }

  return { open, choose, close, saveNew, saveEdit, get state() { return state } }
}

/** Demo mode: the same rules as add_order. */
export function addLocal(orders: Order[], c: AddCommand, at: string): { orders: Order[]; result: AddResult } {
  const answer = (status: AddResult['status'], o: Order, line: AddResult['line'] = null) =>
    ({ status, order: { id: o.id, customer_name: o.customer_name, quantity: o.quantity }, line })
  const prior = orders.find(o => o.lines.some(l => l.id === c.commandId))
  if (prior) {
    const l = prior.lines.find(x => x.id === c.commandId)!
    const same = l.op === 'add' && l.requested_quantity === c.quantity && prior.delivery_date === c.date
      && prior.customer_name.toLowerCase() === c.name.toLowerCase()
    return { orders, result: answer(same ? 'replayed' : 'conflict', prior, l) }
  }
  const open = orders.find(o => !o.delivered && o.delivery_date === c.date
    && o.customer_name.toLowerCase() === c.name.toLowerCase())
  if (open) return { orders, result: answer('exists', open) }
  const line = { id: c.commandId, op: 'add' as const, quantity: c.quantity, requested_quantity: c.quantity,
    message: '', placed_at: at, source: 'staff' }
  const order = normalize({ id: `walkin-${c.commandId}`, customer_name: c.name, delivery_date: c.date,
    delivered: false, delivered_at: null, created_at: at, lines: [line] })
  return { orders: [...orders, order], result: answer('created', order, line) }
}

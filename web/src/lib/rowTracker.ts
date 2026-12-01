// Row commands sent from this screen (spec v4 §7.4): one in flight per order, retried with the same command_id.
import { retry, type Order, type OrderRepo } from './orders'
import { outcome, type RowOp, type RowResult } from './rowCommands'

export function createRowTracker(
  repo: Pick<OrderRepo, 'apply'>,
  onChange: (list: RowResult[], busy: ReadonlySet<string>) => void,
  opts: { now?: () => number; newId?: () => string; tries?: number; backoffMs?: number } = {},
) {
  const now = opts.now ?? (() => Date.now())
  const newId = opts.newId ?? (() => crypto.randomUUID())
  let list: RowResult[] = [] // newest first
  const busy = new Set<string>() // order ids with a command in flight (F8, R15)
  const emit = () => onChange(list, busy)
  const patch = (id: string, p: Partial<RowResult>) => { list = list.map(r => (r.id === id ? { ...r, ...p } : r)); emit() }

  /** Returns the result, or null when this order already has a command in flight. */
  async function apply(order: Pick<Order, 'id' | 'customer_name'>, op: RowOp, quantity: number | null = null) {
    if (busy.has(order.id)) return null
    const id = newId()
    busy.add(order.id)
    list = [{ id, orderId: order.id, name: order.customer_name, op, state: 'sending', at: new Date(now()).toISOString() }, ...list]
    emit()
    try {
      // a lost response is retried with the same command_id, so it replays instead of adding a line (F4, R10)
      const r = await retry(() => repo.apply({ orderId: order.id, op, quantity, commandId: id }), opts.tries ?? 3, opts.backoffMs ?? 400)
      const o = outcome(r)
      busy.delete(order.id)
      patch(id, { ...o, doneAt: o.state === 'done' ? now() : undefined })
    } catch {
      busy.delete(order.id)
      patch(id, { state: 'failed', error: 'network' })
    }
    return list.find(r => r.id === id) ?? null
  }

  function dismiss(id: string) { list = list.filter(r => r.id !== id); emit() }

  /** Shows a command saved elsewhere (the walk-in form) in the same result bar. */
  function report(result: RowResult) { list = [result, ...list]; emit() }

  return { apply, report, dismiss, get list() { return list }, isBusy: (orderId: string) => busy.has(orderId) }
}

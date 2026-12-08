// Row commands (spec v4, v3.3): slide a row, pick Ghi chú / Sửa / Huỷ / Xoá, apply to that order by id. Pure, unit tested.
import type { MessageKey } from '../i18n'
import { isCancelled, normalize, type Order } from './orders'

export type RowOp = 'note' | 'set' | 'cancel' | 'delete'
/** What apply_order_command answers (spec v4 §6). */
export type ApplyStatus = 'created' | 'replayed' | 'conflict' | 'no_open_order' | 'not_open'
export interface ApplyResult {
  status: ApplyStatus
  order: { id: string; quantity: number } | null
  line: { quantity: number } | null
}
export interface RowCommand {
  orderId: string
  op: RowOp
  quantity: number | null
  note?: string // op 'note' only
  commandId: string
}

// §7.1 gesture thresholds
export const LOCK_PX = 10     // the drag direction is decided after this many px
export const OPEN_PX = 40     // a release past this opens the tray
export const BUTTON_PX = 72   // one tray button
export const CONFIRM_MS = 3_000 // F6: Huỷ? / Xoá? reverts after this
export const DONE_VISIBLE_MS = 5_000
export const MAX_RESULTS = 2
export const MAX_QUANTITY = 999

/** F7: what the tray offers for an order. Delivered rows don't slide; a cancelled order can't be cancelled again. */
export function actionsFor(o: Pick<Order, 'delivered' | 'quantity'>): RowOp[] {
  if (o.delivered) return []
  return isCancelled(o as Order) ? ['note', 'set', 'delete'] : ['note', 'set', 'cancel', 'delete']
}

export type Axis = 'none' | 'x' | 'y'

/** One drag on a row: lock the direction, then follow the finger within the tray width (R14). */
export function createSwipe(trayPx: number, startOpen = false) {
  let x0 = 0, y0 = 0, axis: Axis = 'none'
  const base = startOpen ? -trayPx : 0
  let offset = base
  return {
    start(x: number, y: number) { x0 = x; y0 = y; axis = 'none'; offset = base },
    /** Returns the row's offset (≤ 0) and the locked axis. */
    move(x: number, y: number): { axis: Axis; offset: number } {
      const dx = x - x0, dy = y - y0
      if (axis === 'none' && Math.hypot(dx, dy) >= LOCK_PX) axis = Math.abs(dx) > Math.abs(dy) ? 'x' : 'y'
      if (axis === 'x') offset = Math.max(-trayPx, Math.min(0, base + dx))
      return { axis, offset }
    },
    /** True when the tray should stay open after the finger lifts. */
    end(): boolean { return axis === 'x' ? offset <= -OPEN_PX : startOpen },
    get axis() { return axis },
  }
}

/**
 * F6: the two-tap confirmation. The first tap arms one button, the second applies it. It disarms after CONFIRM_MS
 * or when anything else is touched (`reset`).
 */
export function createConfirm(onChange: (armed: string | null) => void, timers = {
  // wrapped: browsers throw "Illegal invocation" when setTimeout is called as a method of another object
  set: (f: () => void, ms: number) => setTimeout(f, ms),
  clear: (t: ReturnType<typeof setTimeout> | undefined) => clearTimeout(t),
}) {
  let armed: string | null = null
  let timer: ReturnType<typeof setTimeout> | undefined
  const arm = (k: string | null) => {
    armed = k
    timers.clear(timer)
    if (k) timer = timers.set(() => arm(null), CONFIRM_MS)
    onChange(armed)
  }
  return {
    /** 'armed' on the first tap, 'confirmed' on the second tap of the same button. */
    tap(key: string): 'armed' | 'confirmed' {
      if (armed === key) { arm(null); return 'confirmed' }
      arm(key)
      return 'armed'
    },
    reset() { if (armed) arm(null) },
    get armed() { return armed },
  }
}

/** §7.2 stepper bounds. Non-numbers read as 0. */
export const clampQuantity = (n: number) => Math.max(0, Math.min(MAX_QUANTITY, Math.trunc(Number.isFinite(n) ? n : 0)))
/** R4: Lưu is off while the number equals the current total. */
export const canSave = (n: number, total: number) => clampQuantity(n) !== total

/** The result-bar entry of one row command. */
export interface RowResult {
  id: string // the command_id
  orderId: string
  name: string
  op: RowOp
  state: 'sending' | 'done' | 'failed'
  error?: 'not_open' | 'conflict' | 'network'
  total?: number // order total after
  delta?: number // the stored line's quantity
  at: string     // when it was sent (ISO)
  doneAt?: number
}

/** Map the RPC answer to the result bar (§7.4). A replay is success: the command was applied once. */
export function outcome(r: ApplyResult): Pick<RowResult, 'state' | 'error' | 'total' | 'delta'> {
  switch (r.status) {
    case 'created':
    case 'replayed': return { state: 'done', total: r.order?.quantity ?? 0, delta: r.line?.quantity ?? 0 }
    case 'conflict': return { state: 'failed', error: 'conflict' }
    case 'no_open_order':
    case 'not_open': return { state: 'failed', error: 'not_open' }
  }
}

type Say = (key: MessageKey, params?: Record<string, string | number>) => string
const ERRORS: Record<NonNullable<RowResult['error']>, MessageKey> = {
  not_open: 'row.notOpen', conflict: 'row.conflict', network: 'row.sendFailed',
}

export function rowResultText(r: RowResult, say: Say): { title: string; detail: string } {
  const name = r.name
  if (r.state === 'sending') return { title: name, detail: say('row.sending') }
  if (r.state === 'failed') return { title: say(ERRORS[r.error ?? 'network']), detail: name }
  if (r.op === 'note') return { title: say('row.noted', { name }), detail: '' }
  if (r.op === 'delete') return { title: say('voice.deleted', { name }), detail: '' }
  if (r.op === 'cancel') return { title: say('voice.cancelled', { name }), detail: '' }
  const quantity = r.total ?? 0
  const before = quantity - (r.delta ?? 0)
  return { title: say('voice.total', { name, quantity }), detail: r.delta ? say('voice.from', { before }) : '' }
}

/** Results still on screen: done ones fade after DONE_VISIBLE_MS, failures stay until dismissed (§7.4). */
export const visibleResults = (list: RowResult[], now: number) =>
  list.filter(r => r.state !== 'done' || now - (r.doneAt ?? now) < DONE_VISIBLE_MS).slice(0, MAX_RESULTS)

/** Demo mode: the same math as apply_order_command + place_order_line (spec v2 §2, v4 §5). */
export function applyLocal(orders: Order[], c: RowCommand, at: string): { orders: Order[]; result: ApplyResult } {
  const none = (status: ApplyStatus): { orders: Order[]; result: ApplyResult } => ({ orders, result: { status, order: null, line: null } })
  const prior = orders.find(o => o.lines.some(l => l.id === c.commandId))
  if (prior) {
    const l = prior.lines.find(x => x.id === c.commandId)!
    const same = l.op === c.op && l.requested_quantity === c.quantity && l.message === (c.note ?? '')
      && prior.id === c.orderId
    return { orders, result: { status: same ? 'replayed' : 'conflict', order: { id: prior.id, quantity: prior.quantity }, line: l } }
  }
  const o = orders.find(x => x.id === c.orderId)
  if (!o || o.delivered) return none('not_open')
  const delta = c.op === 'set' ? c.quantity! - o.quantity : c.op === 'note' ? 0 : -o.quantity
  const line = { id: c.commandId, op: c.op, quantity: delta, requested_quantity: c.quantity, message: c.note ?? '', placed_at: at, source: 'staff' }
  const next = normalize({ ...o, lines: [...o.lines, line] })
  const rest = orders.filter(x => x.id !== o.id)
  return {
    orders: c.op === 'delete' ? rest : [...rest, next],
    result: { status: 'created', order: { id: next.id, quantity: next.quantity }, line },
  }
}

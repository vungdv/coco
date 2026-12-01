import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { translate } from '../i18n'
import { normalize, type Order } from './orders'
import {
  actionsFor, applyLocal, canSave, clampQuantity, CONFIRM_MS, createConfirm, createSwipe, DONE_VISIBLE_MS, outcome,
  rowResultText, visibleResults, type ApplyResult, type RowResult,
} from './rowCommands'
import { createRowTracker } from './rowTracker'

const order = (p: Partial<Order> & { total?: number } = {}): Order => normalize({
  id: 'o1', customer_name: 'Mút Xốp Năm Phương', delivery_date: '2026-11-30', delivered: false, delivered_at: null,
  created_at: '2026-11-30T01:00:00Z',
  lines: [{ id: 'z1', op: 'add', quantity: p.total ?? 7, requested_quantity: p.total ?? 7, message: '7 suất', placed_at: '2026-11-30T01:00:00Z' }],
  ...p,
})
const vi_ = (k: Parameters<typeof translate>[1], p?: Record<string, string | number>) => translate('vi', k, p)

describe('tray actions (F7)', () => {
  it('Given an open order, Then the tray offers Ghi chú before Sửa, then Huỷ and Xoá (v3.3 M1)', () => {
    expect(actionsFor(order())).toEqual(['note', 'set', 'cancel', 'delete'])
  })
  it('Given a cancelled order, Then Huỷ is hidden, so it cannot be cancelled twice (R7)', () => {
    expect(actionsFor(order({ total: 0 }))).toEqual(['note', 'set', 'delete'])
  })
  it('Given a delivered order, Then the row offers nothing and does not slide (R8)', () => {
    expect(actionsFor(order({ delivered: true }))).toEqual([])
  })
})

describe('slide to reveal (R14)', () => {
  it('Given a drag 60 px left, When released, Then the tray stays open', () => {
    const s = createSwipe(216)
    s.start(300, 100)
    expect(s.move(240, 102)).toEqual({ axis: 'x', offset: -60 })
    expect(s.end()).toBe(true)
  })
  it('Given a mostly vertical drag, Then the axis locks to y, so the list scrolls and no tray opens', () => {
    const s = createSwipe(216)
    s.start(300, 100)
    expect(s.move(292, 140).axis).toBe('y')
    expect(s.move(200, 140).offset).toBe(0)
    expect(s.end()).toBe(false)
  })
  it('Given less than 10 px of movement, Then no direction is chosen yet (a tap is still a tap)', () => {
    const s = createSwipe(216)
    s.start(300, 100)
    expect(s.move(294, 104).axis).toBe('none')
  })
  it('Given a short drag under 40 px, When released, Then the tray snaps shut', () => {
    const s = createSwipe(216)
    s.start(300, 100)
    s.move(270, 100)
    expect(s.end()).toBe(false)
  })
  it('Given a long drag, Then the row never moves further than the tray width or to the right', () => {
    const s = createSwipe(144)
    s.start(300, 100)
    expect(s.move(0, 100).offset).toBe(-144)
    expect(s.move(400, 100).offset).toBe(0)
  })
  it('Given an open tray, When the chef slides right, Then it closes', () => {
    const s = createSwipe(216, true)
    s.start(100, 100)
    expect(s.move(400, 100).offset).toBe(0)
    expect(s.end()).toBe(false)
  })
})

describe('confirmation (F6, R5, R6)', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('Given Huỷ is tapped once, Then it is armed; tapped again, Then it is confirmed', () => {
    const c = createConfirm(() => {})
    expect(c.tap('o1:cancel')).toBe('armed')
    expect(c.tap('o1:cancel')).toBe('confirmed')
    expect(c.armed).toBe(null)
  })
  it('Given Xoá is armed and 3 s pass, Then it reverts, so a late tap only arms it again', () => {
    const seen: (string | null)[] = []
    const c = createConfirm(a => seen.push(a))
    c.tap('o1:delete')
    vi.advanceTimersByTime(CONFIRM_MS)
    expect(c.armed).toBe(null)
    expect(c.tap('o1:delete')).toBe('armed')
    expect(seen).toEqual(['o1:delete', null, 'o1:delete'])
  })
  it('Given Huỷ is armed, When Xoá is tapped, Then Xoá is armed instead and nothing is confirmed', () => {
    const c = createConfirm(() => {})
    c.tap('o1:cancel')
    expect(c.tap('o1:delete')).toBe('armed')
    expect(c.armed).toBe('o1:delete')
  })
  it('Given an armed button, When anything else is touched, Then it disarms', () => {
    const c = createConfirm(() => {})
    c.tap('o1:delete')
    c.reset()
    expect(c.tap('o1:delete')).toBe('armed')
  })
})

describe('Sửa stepper (§7.2, R4)', () => {
  it('Given any input, Then the number stays within 0–999 and is whole', () => {
    expect([clampQuantity(-1), clampQuantity(4.7), clampQuantity(1200), clampQuantity(Number('abc'))]).toEqual([0, 4, 999, 0])
  })
  it('Given the number equals the current total, Then Lưu is disabled', () => {
    expect(canSave(7, 7)).toBe(false)
    expect(canSave(4, 7)).toBe(true)
    expect(canSave(0, 7)).toBe(true)
  })
})

describe('outcome and result text (§7.4)', () => {
  const res = (p: Partial<RowResult>): RowResult =>
    ({ id: 'c1', orderId: 'o1', name: 'Lê Hương', op: 'set', state: 'done', at: '2026-11-30T02:00:00Z', ...p })
  const ar = (status: ApplyResult['status'], total = 4, delta = -3): ApplyResult =>
    ({ status, order: { id: 'o1', quantity: total }, line: { quantity: delta } })

  it('Given created or replayed, Then it is done with the new total and delta (R10)', () => {
    expect(outcome(ar('created'))).toEqual({ state: 'done', total: 4, delta: -3 })
    expect(outcome(ar('replayed'))).toEqual({ state: 'done', total: 4, delta: -3 })
  })
  it('Given not_open or no_open_order, Then it fails as "delivered or deleted" (R8)', () => {
    expect(outcome(ar('not_open')).error).toBe('not_open')
    expect(outcome(ar('no_open_order')).error).toBe('not_open')
    expect(outcome(ar('conflict')).error).toBe('conflict')
  })
  it('Given a set from 7 to 4, Then the bar says "Lê Hương = 4 suất" and "từ 7"', () => {
    expect(rowResultText(res({ total: 4, delta: -3 }), vi_)).toEqual({ title: 'Lê Hương = 4 suất', detail: 'từ 7' })
  })
  it('Given cancel and delete, Then the bar names the order', () => {
    expect(rowResultText(res({ op: 'cancel' }), vi_).title).toBe('Đã huỷ đơn Lê Hương')
    expect(rowResultText(res({ op: 'delete' }), vi_).title).toBe('Đã xoá đơn Lê Hương')
  })
  it('Given a failure, Then the bar shows the reason in Vietnamese', () => {
    expect(rowResultText(res({ state: 'failed', error: 'not_open' }), vi_).title).toBe('Đơn đã giao hoặc đã xoá')
    expect(rowResultText(res({ state: 'failed', error: 'network' }), vi_).title).toBe('Không gửi được, thử lại')
  })
  it('Given a done result older than 5 s, Then it fades, but a failure stays; at most 2 show', () => {
    const now = 100_000
    const list = [res({ id: 'a', doneAt: now - DONE_VISIBLE_MS }), res({ id: 'b', state: 'failed', error: 'network' }),
      res({ id: 'c', doneAt: now - 1000 }), res({ id: 'd', state: 'sending' })]
    expect(visibleResults(list, now).map(r => r.id)).toEqual(['b', 'c'])
  })
})

describe('demo math (same as apply_order_command)', () => {
  const at = '2026-11-30T03:00:00Z'
  it('Given total 7, When set 4, Then a staff "=4" line with delta −3 (R1)', () => {
    const out = applyLocal([order()], { orderId: 'o1', op: 'set', quantity: 4, commandId: 'k1' }, at)
    expect(out.result).toMatchObject({ status: 'created', order: { quantity: 4 }, line: { quantity: -3, source: 'staff' } })
  })
  it('Given the same command again, Then replayed; the same id with other content, Then conflict (R10)', () => {
    const first = applyLocal([order()], { orderId: 'o1', op: 'set', quantity: 4, commandId: 'k1' }, at).orders
    expect(applyLocal(first, { orderId: 'o1', op: 'set', quantity: 4, commandId: 'k1' }, at).result.status).toBe('replayed')
    expect(applyLocal(first, { orderId: 'o1', op: 'set', quantity: 5, commandId: 'k1' }, at).result.status).toBe('conflict')
  })
  it('Given delete, Then the order leaves the list; given a delivered order, Then not_open (R6, R8)', () => {
    expect(applyLocal([order()], { orderId: 'o1', op: 'delete', quantity: null, commandId: 'k2' }, at).orders).toEqual([])
    expect(applyLocal([order({ delivered: true })], { orderId: 'o1', op: 'cancel', quantity: null, commandId: 'k3' }, at)
      .result.status).toBe('not_open')
  })
})

describe('row tracker (F4, F8)', () => {
  const ok: ApplyResult = { status: 'created', order: { id: 'o1', quantity: 0 }, line: { quantity: -7 } }
  let n = 0
  const opts = { newId: () => `k${++n}`, tries: 3, backoffMs: 0 }
  beforeEach(() => { n = 0 })

  it('Given Huỷ is confirmed twice quickly, Then one call is sent and the second is ignored (R15)', async () => {
    const apply = vi.fn(async () => ok)
    const t = createRowTracker({ apply }, () => {}, opts)
    const [a, b] = await Promise.all([t.apply(order(), 'cancel'), t.apply(order(), 'cancel')])
    expect(apply).toHaveBeenCalledTimes(1)
    expect(a?.state).toBe('done')
    expect(b).toBe(null)
  })
  it('Given the first response is lost, When it retries, Then it reuses the same command_id (R10)', async () => {
    const apply = vi.fn().mockRejectedValueOnce(new Error('timeout')).mockResolvedValueOnce({ ...ok, status: 'replayed' })
    const t = createRowTracker({ apply }, () => {}, opts)
    const r = await t.apply(order(), 'cancel')
    expect(apply.mock.calls.map(c => c[0].commandId)).toEqual(['k1', 'k1'])
    expect(r?.state).toBe('done')
  })
  it('Given the network keeps failing, Then the result shows "try again" and the row is free again', async () => {
    const apply = vi.fn().mockRejectedValue(new Error('offline'))
    const t = createRowTracker({ apply }, () => {}, opts)
    const r = await t.apply(order(), 'set', 4)
    expect(r).toMatchObject({ state: 'failed', error: 'network' })
    expect(t.isBusy('o1')).toBe(false)
  })
  it('Given a command in flight, Then the order is busy until it ends', async () => {
    let resolve!: (r: ApplyResult) => void
    const apply = vi.fn(() => new Promise<ApplyResult>(r => (resolve = r)))
    const t = createRowTracker({ apply }, () => {}, opts)
    const p = t.apply(order(), 'set', 4)
    expect(t.isBusy('o1')).toBe(true)
    expect(t.list[0].state).toBe('sending')
    resolve(ok)
    await p
    expect(t.isBusy('o1')).toBe(false)
  })
})

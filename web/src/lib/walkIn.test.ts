import { describe, expect, it, vi } from 'vitest'
import { normalize, type Order } from './orders'
import type { ApplyResult, RowCommand, RowResult } from './rowCommands'
import { addLocal, createWalkIn, type AddCommand, type AddResult, type WalkInState } from './walkIn'

const D = '2030-04-01'
const order = (id: string, name: string, quantity = 7): Order => normalize({
  id, customer_name: name, delivery_date: D, delivered: false, delivered_at: null, created_at: 'c', quantity,
})
const created = (c: AddCommand): AddResult =>
  ({ status: 'created', order: { id: 'new', customer_name: c.name, quantity: c.quantity }, line: { quantity: c.quantity } })

function setup(orders: Order[] = []) {
  let n = 0
  const add = vi.fn(async (c: AddCommand) => created(c))
  const apply = vi.fn(async (c: RowCommand): Promise<ApplyResult> =>
    ({ status: 'created', order: { id: c.orderId, quantity: c.quantity! }, line: { quantity: c.quantity! - 7 } }))
  const saved: RowResult[] = []
  const walk = createWalkIn({ add, apply }, () => orders, () => {}, r => saved.push(r),
    { newId: () => `id-${++n}`, backoffMs: 0, now: () => 0 })
  const step = () => (walk.state as WalkInState).step
  return { walk, add, apply, saved, step, orders }
}

describe('walk-in flow: main scenarios', () => {
  it('Given a new name, When saved, Then add_order runs once and the dialog closes (N1, F4, F5)', async () => {
    const t = setup()
    t.walk.open('Lê Hương.', D)
    expect(t.step()).toEqual({ kind: 'new', name: 'Lê Hương' })
    await t.walk.saveNew('Lê Hương', 4)
    expect(t.add).toHaveBeenCalledWith({ date: D, name: 'Lê Hương', quantity: 4, commandId: 'id-1' })
    expect(t.walk.state).toBeNull()
    expect(t.saved).toMatchObject([{ name: 'Lê Hương', total: 4, delta: 0, state: 'done' }])
  })

  it('Given one open order with the name, When confirmed and saved, Then it is set (N2, N3)', async () => {
    const t = setup([order('a', 'Lê Hương')])
    t.walk.open('hương lê', D)
    expect(t.step().kind).toBe('confirm')
    t.walk.choose(t.orders[0])
    await t.walk.saveEdit(4)
    expect(t.apply).toHaveBeenCalledWith({ orderId: 'a', op: 'set', quantity: 4, commandId: 'id-1' })
    expect(t.add).not.toHaveBeenCalled()
    expect(t.saved).toMatchObject([{ name: 'Lê Hương', total: 4, delta: -3 }])
  })

  it('Given two orders with the name, Then they are listed (N5)', () => {
    const t = setup([order('a', 'Lê Hương'), order('b', 'Chị Lê Hương')])
    t.walk.open('Lê Hương', D)
    expect(t.step()).toMatchObject({ kind: 'pick', orders: [{ id: 'a' }, { id: 'b' }] })
  })
})

describe('walk-in flow: edge cases and failures', () => {
  it('Given the name is edited to an existing one, When saved, Then it asks and stores nothing (F3)', async () => {
    const t = setup([order('a', 'Lan')])
    t.walk.open('Lam', D)
    await t.walk.saveNew('Lan', 2)
    expect(t.step().kind).toBe('confirm')
    expect(t.add).not.toHaveBeenCalled()
  })

  it('Given another phone created the order, When saved, Then it asks about that order (U3)', async () => {
    const t = setup()
    t.add.mockResolvedValueOnce({ status: 'exists', order: { id: 'x', customer_name: 'Lan', quantity: 3 }, line: null })
    t.walk.open('Lan', D)
    await t.walk.saveNew('Lan', 2)
    expect(t.step()).toMatchObject({ kind: 'confirm', order: { id: 'x', quantity: 3 } })
    expect(t.saved).toEqual([])
  })

  it('Given Lưu is tapped twice, Then one call is sent (U2)', async () => {
    const t = setup()
    t.walk.open('Lan', D)
    await Promise.all([t.walk.saveNew('Lan', 2), t.walk.saveNew('Lan', 2)])
    expect(t.add).toHaveBeenCalledTimes(1)
  })

  it('Given the network fails, Then the form stays open and a retry reuses the id (U2, U4)', async () => {
    const t = setup()
    t.add.mockRejectedValue(new Error('offline'))
    t.walk.open('Lan', D)
    await t.walk.saveNew('Lan', 2)
    expect(t.walk.state).toMatchObject({ error: 'network', saving: false, step: { kind: 'new' } })
    await t.walk.saveNew('Lan', 2)
    await t.walk.saveNew('Lan', 3)
    expect([...new Set(t.add.mock.calls.map(c => c[0].commandId))]).toEqual(['id-1', 'id-2'])
  })

  it('Given the order was delivered meanwhile, When the edit is saved, Then not_open shows in the form (U4)', async () => {
    const t = setup([order('a', 'Lan')])
    t.apply.mockResolvedValueOnce({ status: 'not_open', order: null, line: null })
    t.walk.open('Lan', D)
    t.walk.choose(t.orders[0])
    await t.walk.saveEdit(2)
    expect(t.walk.state).toMatchObject({ error: 'not_open', step: { kind: 'edit' } })
  })

  it('Given the dialog is closed during a save, Then the result still shows and nothing reopens', async () => {
    const t = setup()
    t.walk.open('Lan', D)
    const p = t.walk.saveNew('Lan', 2)
    t.walk.close()
    await p
    expect(t.walk.state).toBeNull()
    expect(t.saved).toHaveLength(1)
  })

  it('Given no words, Then nothing opens (G5)', () => {
    const t = setup()
    t.walk.open('  ', D)
    expect(t.walk.state).toBeNull()
  })
})

describe('demo add_order', () => {
  const c = { date: D, name: 'Lan', quantity: 2, commandId: 'k' }
  it('creates once, replays the same command and reports an existing order', () => {
    const first = addLocal([], c, 'now')
    expect(first.result.status).toBe('created')
    expect(addLocal(first.orders, c, 'now').result.status).toBe('replayed')
    expect(addLocal(first.orders, { ...c, commandId: 'k2', name: 'lan' }, 'now').result.status).toBe('exists')
  })
})

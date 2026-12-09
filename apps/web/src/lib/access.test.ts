import { describe, expect, it } from 'vitest'
import { checkAccess, forgetRestaurantData, type KeyValueStore } from './access'

function memoryStore(init: Record<string, string> = {}): KeyValueStore & { all(): Record<string, string> } {
  const m = new Map(Object.entries(init))
  return {
    getItem: k => m.get(k) ?? null,
    setItem: (k, v) => { m.set(k, v) },
    removeItem: k => { m.delete(k) },
    key: i => [...m.keys()][i] ?? null,
    get length() { return m.size },
    all: () => Object.fromEntries(m),
  }
}
const R1 = '00000000-0000-0000-0000-000000000001'
const saved = { 'bpb:orders:2030-01-01': '[]', 'bpb:orders:2030-01-02': '[]', 'bpb:locale': 'vi', 'bpb:demo-orders-v2': '[]' }
const offline = async (): Promise<string | null> => { throw new TypeError('Failed to fetch') }

describe('access from membership: main scenarios', () => {
  it('given a member, when the app checks access, then it opens the board and remembers the answer', async () => {
    const store = memoryStore()
    expect(await checkAccess('u1', async () => R1, store)).toBe('member')
    expect(store.getItem('bpb:access:u1')).toBe('member')
  })

  it('given a signed-in person who is not a member, then the app says no access (restaurants 1.3)', async () => {
    expect(await checkAccess('u1', async () => null, memoryStore())).toBe('none')
  })

  it('given a removed member, when the app checks again, then it removes the saved orders (restaurants 1.4, 1.5)', async () => {
    const store = memoryStore({ ...saved, 'bpb:access:u1': 'member' })
    expect(await checkAccess('u1', async () => null, store)).toBe('none')
    expect(store.all()).toEqual({ 'bpb:locale': 'vi', 'bpb:demo-orders-v2': '[]' })
  })

  it('when staff sign out, then the saved orders and remembered answers go; language and demo data stay (1.5)', () => {
    const store = memoryStore({ ...saved, 'bpb:access:u1': 'member', 'bpb:access:u2': 'member' })
    forgetRestaurantData(store)
    expect(store.all()).toEqual({ 'bpb:locale': 'vi', 'bpb:demo-orders-v2': '[]' })
  })
})

describe('access from membership: offline start', () => {
  it('given a member checked before, when the phone starts offline, then the board opens with its saved copy', async () => {
    const store = memoryStore({ ...saved, 'bpb:access:u1': 'member' })
    expect(await checkAccess('u1', offline, store)).toBe('member')
    expect(store.getItem('bpb:orders:2030-01-01')).toBe('[]')
  })

  it('given no remembered answer, when the check fails, then access is unknown and nothing is removed', async () => {
    const store = memoryStore(saved)
    expect(await checkAccess('u1', offline, store)).toBe('unknown')
    expect(store.all()).toEqual(saved)
  })

  it('given another user was a member on this phone, when a new user starts offline, then that answer is not used', async () => {
    const store = memoryStore({ 'bpb:access:u1': 'member' })
    expect(await checkAccess('u2', offline, store)).toBe('unknown')
  })
})

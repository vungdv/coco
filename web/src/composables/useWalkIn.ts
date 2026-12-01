import { shallowRef } from 'vue'
import type { Order, OrderRepo } from '../lib/orders'
import type { RowResult } from '../lib/rowCommands'
import { createWalkIn, type WalkInState } from '../lib/walkIn'

/** Vue wrapper around the walk-in flow (spec v3.2). */
export function useWalkIn(repo: OrderRepo, orders: () => Order[], onSaved: (r: RowResult) => void) {
  const state = shallowRef<WalkInState | null>(null)
  const walk = createWalkIn(repo, orders, s => (state.value = s), onSaved)
  return { state, walk }
}

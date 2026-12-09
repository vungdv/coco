// The queue store for one caller: every claim and outcome acts for the API key's restaurant, never one named in a
// request (restaurants 3.1, 3.2).
import type { CommandStore } from './handler.ts'

export type Rpc = (fn: string, args: Record<string, unknown>) => Promise<unknown>

export function commandStore(rpc: Rpc, restaurantId: string): CommandStore {
  return {
    claim: () => rpc('claim_voice_command', { p_restaurant_id: restaurantId }),
    finish: (p_id, p_status, p_result) =>
      rpc('finish_voice_command', { p_id, p_status, p_result, p_restaurant_id: restaurantId }),
  }
}

// The login QR store for one caller: every call acts for the API key's restaurant, never one named in a request.
import type { LoginQrStore } from './handler.ts'

export type Rpc = (fn: string, args: Record<string, unknown>) => Promise<unknown>

export function loginQrStore(rpc: Rpc, restaurantId: string): LoginQrStore {
  const p_restaurant_id = restaurantId
  return {
    put: async (p_image, p_captured_at, p_expires_at) => {
      await rpc('zalo_login_qr_put', { p_restaurant_id, p_image, p_captured_at, p_expires_at })
    },
    clear: async () => {
      await rpc('zalo_login_qr_clear', { p_restaurant_id })
    },
  }
}

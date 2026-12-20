import { createClient, type RealtimeChannel } from '@supabase/supabase-js'
import { ORDER_COLUMNS, normalize, type OrderRepo, withTimeout } from './orders'
import type { LoginQrRepo } from './loginQr'
import type { ApplyResult } from './rowCommands'
import type { AddResult } from './walkIn'

const url = import.meta.env.VITE_SUPABASE_URL as string | undefined
const key = import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined

export const hasBackend = !!(url && key)
export const supabase = hasBackend ? createClient(url!, key!) : null

/**
 * A Realtime channel that joins only once a session exists. Joined earlier, it carries the anon key and row level
 * security silently drops every event. `onJoined` catches up on what changed before the join (or before sign-in).
 */
export function liveChannel(name: string, setup: (ch: RealtimeChannel) => RealtimeChannel, onJoined?: () => void) {
  let channel: RealtimeChannel | null = null
  let closed = false
  const { data } = supabase!.auth.onAuthStateChange((_event, session) => {
    if (!session) return
    setTimeout(async () => { // outside the auth callback: supabase-js deadlocks on calls made inside it
      if (closed || channel) return
      channel = setup(supabase!.channel(name))
      await supabase!.realtime.setAuth(session.access_token)
      if (!closed) channel.subscribe(status => { if (status === 'SUBSCRIBED') onJoined?.() })
    })
  })
  return () => {
    closed = true
    data.subscription.unsubscribe()
    if (channel) supabase!.removeChannel(channel)
  }
}

export const supabaseRepo: OrderRepo = {
  mode: 'supabase',
  async list(date) {
    const { data, error } = await withTimeout(
      supabase!.from('orders').select(ORDER_COLUMNS).eq('delivery_date', date).is('deleted_at', null).order('created_at').limit(500))
    if (error) throw error
    return (data as unknown as Parameters<typeof normalize>[0][]).map(normalize)
  },
  async setDelivered(id, delivered) {
    const { error } = await withTimeout(supabase!.rpc('set_delivered', { p_id: id, p_delivered: delivered }))
    if (error) throw error
  },
  async apply({ orderId, op, quantity, note, commandId }) {
    const { data, error } = await withTimeout(supabase!.rpc('apply_order_command',
      { p_order_id: orderId, p_op: op, p_quantity: quantity, p_command_id: commandId, ...(note && { p_note: note }) }))
    if (error) throw error
    return data as ApplyResult
  },
  async add({ date, name, quantity, commandId }) {
    const { data, error } = await withTimeout(supabase!.rpc('add_order',
      { p_delivery_date: date, p_customer_name: name, p_quantity: quantity, p_command_id: commandId }))
    if (error) throw error
    return data as AddResult
  },
  subscribe(date, onChange) {
    return liveChannel(`orders:${date}`, ch => ch.on('postgres_changes',
      { event: '*', schema: 'public', table: 'orders', filter: `delivery_date=eq.${date}` }, onChange), onChange)
  },
}

/** The Zalo login code (order-board 9.x): one row at most, RLS to the restaurant's members. */
export const supabaseLoginQrRepo: LoginQrRepo = {
  async get() {
    const { data, error } = await withTimeout(supabase!.from('zalo_login_qr').select('image, expires_at').limit(1))
    if (error) throw error
    const row = (data as { image: string; expires_at: string }[])[0]
    return row ? { image: row.image, expiresAt: row.expires_at } : null
  },
  subscribe(onChange) {
    return liveChannel('zalo_login_qr', ch => ch.on('postgres_changes',
      { event: '*', schema: 'public', table: 'zalo_login_qr' }, onChange), onChange)
  },
}

/** The signed-in person's restaurant, or null when they are not a member (restaurants my_restaurant_id()). */
export async function myRestaurantId(): Promise<string | null> {
  const { data, error } = await withTimeout(supabase!.rpc('my_restaurant_id'))
  if (error) throw error
  return (data as string | null) ?? null
}

export async function checkHealth(): Promise<boolean> {
  if (!supabase) return false
  try {
    const { error } = await withTimeout(supabase.from('orders').select('id').limit(1))
    return !error
  } catch { return false }
}

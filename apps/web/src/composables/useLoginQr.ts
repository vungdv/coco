import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { msUntilExpiry, validQr, type LoginQr, type LoginQrRepo } from '../lib/loginQr'
import { sessionState } from './useSession'

/**
 * The Zalo login code for the signed-in restaurant (order-board 9.x). Kept in memory only (9.5). A failed read
 * shows nothing and never touches the orders (9.7); being offline shows nothing (9.6).
 */
export function useLoginQr(repo: LoginQrRepo | null, online: { value: boolean }) {
  const stored = ref<LoginQr | null>(null)
  const now = ref(Date.now())
  let unsub: (() => void) | null = null
  let timer: ReturnType<typeof setTimeout> | undefined
  let seq = 0

  const qr = computed(() => (online.value ? validQr(stored.value, now.value) : null))

  async function load() {
    const n = ++seq
    try {
      const row = await repo!.get()
      if (n === seq) stored.value = row
    } catch { if (n === seq) stored.value = null }
  }
  function stop() {
    unsub?.(); unsub = null
    clearTimeout(timer); seq++; stored.value = null // 9.5: dropped on sign-out or lost access
  }

  // Hide at expiry without a reload (9.3).
  watch(stored, v => {
    clearTimeout(timer)
    if (!v) return
    const ms = msUntilExpiry(v)
    timer = setTimeout(() => { now.value = Date.now() }, ms + 50)
  })
  watch(() => online.value, o => { if (o) { now.value = Date.now(); if (unsub) load() } })
  watch(() => sessionState.value === 'ok', ok => {
    if (!repo) return
    if (ok && !unsub) { now.value = Date.now(); unsub = repo.subscribe(() => { now.value = Date.now(); load() }) }
    else if (!ok) stop()
  }, { immediate: true })
  onBeforeUnmount(stop)

  return { qr }
}

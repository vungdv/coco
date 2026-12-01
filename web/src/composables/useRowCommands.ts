import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import type { OrderRepo } from '../lib/orders'
import { visibleResults, type RowResult } from '../lib/rowCommands'
import { createRowTracker } from '../lib/rowTracker'

/** Vue wrapper around the row-command tracker: reactive results and in-flight orders (spec v4 §7.4). */
export function useRowCommands(repo: OrderRepo) {
  const list = shallowRef<RowResult[]>([])
  const busy = shallowRef<ReadonlySet<string>>(new Set())
  const now = ref(Date.now())
  const tracker = createRowTracker(repo, (l, b) => { list.value = l; busy.value = new Set(b); now.value = Date.now() })
  const results = computed(() => visibleResults(list.value, now.value))

  let timer: ReturnType<typeof setInterval>
  onMounted(() => { timer = setInterval(() => { if (list.value.length) now.value = Date.now() }, 500) })
  onBeforeUnmount(() => clearInterval(timer))

  return { results, busy, apply: tracker.apply, report: tracker.report, dismiss: tracker.dismiss }
}

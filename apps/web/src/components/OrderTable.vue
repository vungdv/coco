<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import MicIcon from './MicIcon.vue'
import { isCancelled, lineLabel, showLines, type Order } from '../lib/orders'
import { actionsFor, BUTTON_PX, createConfirm, createSwipe, type RowOp } from '../lib/rowCommands'
import { formatTime } from '../lib/date'
import { t } from '../i18n'
const props = defineProps<{ orders: Order[]; disabled: boolean; highlight?: string | null; busy?: ReadonlySet<string>; noteOff?: boolean }>()
const emit = defineEmits<{ toggle: [id: string]; edit: [order: Order]; note: [order: Order]; command: [order: Order, op: 'cancel' | 'delete'] }>()
const open = ref<string | null>(null)
const table = ref<HTMLElement>()
// bring the order a command changed into view; also when its row arrives after the request
watch(() => props.highlight && props.orders.some(o => o.id === props.highlight) ? props.highlight : null, async (id) => {
  if (!id) return
  await nextTick()
  table.value?.querySelector(`[data-id="${CSS.escape(id)}"]`)?.scrollIntoView({ block: 'center', behavior: 'smooth' })
}, { immediate: true })

// spec v4 §7.1: slide a row left to show its commands; one tray at a time
const trayOpen = ref<string | null>(null)
const drag = ref<{ id: string; offset: number } | null>(null)
let swipe: ReturnType<typeof createSwipe> | null = null
let swiped = false // a drag ends with a click: don't let it expand the row
const armed = ref<string | null>(null)
const confirm = createConfirm(k => (armed.value = k))

const trayWidth = (o: Order) => actionsFor(o).length * BUTTON_PX
const offsetOf = (o: Order) => drag.value?.id === o.id ? drag.value.offset : trayOpen.value === o.id ? -trayWidth(o) : 0

function closeTray() { trayOpen.value = null; confirm.reset() }

function onDown(e: PointerEvent, o: Order) {
  swiped = false
  if (!actionsFor(o).length || e.button !== 0) return
  swipe = createSwipe(trayWidth(o), trayOpen.value === o.id)
  swipe.start(e.clientX, e.clientY)
  drag.value = null
}
function onMove(e: PointerEvent, o: Order) {
  if (!swipe) return
  const { axis, offset } = swipe.move(e.clientX, e.clientY)
  if (axis === 'y') { swipe = null; return } // let the list scroll (R14)
  if (axis === 'x') {
    if (!drag.value) (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId)
    drag.value = { id: o.id, offset }
    swiped = true
  }
}
function onUp(o: Order) {
  if (!swipe) return
  const keep = swipe.axis === 'x' ? swipe.end() : null
  swipe = null
  drag.value = null
  if (keep === null) return
  if (keep) { if (trayOpen.value !== o.id) confirm.reset(); trayOpen.value = o.id } else if (trayOpen.value === o.id) closeTray()
}
function onCancel() { swipe = null; drag.value = null }
function onRowClick(o: Order) {
  if (swiped) { swiped = false; return }
  if (trayOpen.value) { closeTray(); return }
  open.value = open.value === o.id ? null : o.id
}

/** F6: Huỷ and Xoá need a second tap. Ghi chú and Sửa open a sheet. */
function onAction(o: Order, op: RowOp) {
  if (op === 'note') { closeTray(); emit('note', o); return }
  if (op === 'set') { closeTray(); emit('edit', o); return }
  if (confirm.tap(`${o.id}:${op}`) === 'confirmed') { closeTray(); emit('command', o, op) }
}
const isArmed = (o: Order, op: RowOp) => armed.value === `${o.id}:${op}`

// close on a touch outside the open row, or on scroll
function onDocDown(e: PointerEvent) {
  if (!trayOpen.value) return
  const row = (e.target as Element | null)?.closest?.('[data-slide]')
  if (row?.getAttribute('data-slide') !== trayOpen.value) closeTray()
  else if (!(e.target as Element).closest('.tray')) confirm.reset()
}
const onScroll = () => { if (trayOpen.value && !drag.value) closeTray() }
onMounted(() => {
  document.addEventListener('pointerdown', onDocDown, true)
  window.addEventListener('scroll', onScroll, { passive: true })
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocDown, true)
  window.removeEventListener('scroll', onScroll)
  confirm.reset()
})
// a row that can no longer slide (delivered elsewhere, deleted) closes its tray
watch(() => props.orders, (list) => {
  const o = list.find(x => x.id === trayOpen.value)
  if (trayOpen.value && (!o || !actionsFor(o).length)) closeTray()
})
const label: Record<RowOp, 'row.note' | 'row.edit' | 'row.cancel' | 'row.delete'> = { note: 'row.note', set: 'row.edit', cancel: 'row.cancel', delete: 'row.delete' }
const armedLabel: Record<RowOp, 'row.note' | 'row.edit' | 'row.confirmCancel' | 'row.confirmDelete'> = { note: 'row.note', set: 'row.edit', cancel: 'row.confirmCancel', delete: 'row.confirmDelete' }
</script>
<template>
  <div ref="table" class="card" role="table" :aria-label="t('orders.label')">
    <div class="row head" role="row">
      <span class="c-check" /><span>{{ t('orders.name') }}</span><span class="c-qty">{{ t('orders.qty') }}</span><span>{{ t('orders.message') }}</span>
    </div>
    <div v-for="o in orders" :key="o.id" class="slide" :data-slide="o.id" role="presentation">
      <div v-if="actionsFor(o).length" class="tray" :class="{ shown: offsetOf(o) < 0 }" :style="{ width: `${trayWidth(o)}px` }"
        :aria-hidden="trayOpen !== o.id">
        <button v-for="op in actionsFor(o)" :key="op" type="button" class="tray-btn" :class="[op, { armed: isArmed(o, op) }]"
          :disabled="disabled || busy?.has(o.id) || (op === 'note' && noteOff)" :tabindex="trayOpen === o.id ? 0 : -1" @click="onAction(o, op)">
          {{ t(isArmed(o, op) ? armedLabel[op] : label[op]) }}
        </button>
      </div>
      <div class="row" :data-id="o.id" role="row"
        :class="{ done: o.delivered, cancelled: isCancelled(o), open: open === o.id, hl: highlight === o.id,
          sliding: drag?.id === o.id, busy: busy?.has(o.id) }"
        :style="offsetOf(o) ? { transform: `translateX(${offsetOf(o)}px)` } : undefined"
        @pointerdown="onDown($event, o)" @pointermove="onMove($event, o)" @pointerup="onUp(o)"
        @pointercancel="onCancel" @click="onRowClick(o)">
        <label class="c-check" @click.stop>
          <input type="checkbox" :checked="o.delivered" :disabled="disabled || isCancelled(o)"
            :aria-label="t('orders.markDelivered', { name: o.customer_name })" @change="$emit('toggle', o.id)" />
          <span class="box" />
        </label>
        <span class="who">
          <span class="name">{{ o.customer_name }}<em v-if="isCancelled(o)" class="tag"> · {{ t('orders.cancelled') }}</em><em v-if="o.pending" class="pend"> · {{ t('orders.pending') }}</em></span>
          <time class="time" :datetime="o.placed_at">{{ formatTime(o.placed_at) }}</time>
          <button v-if="actionsFor(o).length" type="button" class="cmd-open" :aria-expanded="trayOpen === o.id"
            @click.stop="trayOpen === o.id ? closeTray() : (trayOpen = o.id)">{{ t('row.commands', { name: o.customer_name }) }}</button>
        </span>
        <span class="c-qty">{{ o.quantity }}</span>
        <ul v-if="showLines(o)" class="msg lines">
          <li v-for="l in o.lines" :key="l.id">
            <span v-if="l.source === 'voice'" class="by-voice" role="img" :aria-label="t('orders.voice')"><MicIcon :size="14" /></span>
            <b class="delta" :class="l.op">{{ lineLabel(l) }}</b> {{ l.message }}
            <time class="time" :datetime="l.placed_at">{{ formatTime(l.placed_at) }}</time>
          </li>
        </ul>
        <span v-else class="msg">{{ o.lines[0]?.message }}</span>
      </div>
    </div>
  </div>
</template>

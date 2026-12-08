<script setup lang="ts">
// spec v3.3 M2–M7: record a note by voice. There is no text box.
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import MicIcon from './MicIcon.vue'
import { canSaveNote, tooLong, type NoteOrder, type NoteState } from '../lib/noteSheet'
import { slidToCancel } from '../lib/voice'
import { t, type MessageKey } from '../i18n'

const props = defineProps<{ state: NoteState; order: NoteOrder; disabled: boolean; micOff: boolean }>()
const emit = defineEmits<{ start: []; finish: []; cancel: []; save: []; close: [] }>()

const listening = computed(() => props.state.phase !== 'idle')
const holdOff = computed(() => props.disabled || props.micOff || props.state.saving)
const long = computed(() => tooLong(props.state.note))
const ERRORS: Record<NonNullable<NoteState['error']>, MessageKey> = {
  not_heard: 'note.notHeard', mic_blocked: 'note.micBlocked', network: 'row.sendFailed', conflict: 'row.conflict',
}
const message = computed<MessageKey | null>(() =>
  props.state.error ? ERRORS[props.state.error] : long.value && !listening.value ? 'note.tooLong' : null)

// Hold to record, let go to stop, slide left to drop. After Nói lại the recording runs hands-free until a tap.
const held = ref(false)
let startX = 0
function press(x: number) {
  held.value = true
  startX = x
  emit('start') // ignored when a recording is already running
}
function release() {
  if (!held.value) return
  held.value = false
  emit('finish')
}
function drop() {
  if (!held.value) return
  held.value = false
  emit('cancel')
}
function down(e: PointerEvent) {
  if (e.button !== 0) return
  ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  press(e.clientX)
}
const move = (e: PointerEvent) => { if (held.value && slidToCancel(startX, e.clientX)) drop() }
const isKey = (e: KeyboardEvent) => e.key === ' ' || e.key === 'Enter'
function keydown(e: KeyboardEvent) { if (isKey(e)) { e.preventDefault(); if (!e.repeat) press(0) } }
function keyup(e: KeyboardEvent) { if (isKey(e)) { e.preventDefault(); release() } }

const sheet = ref<HTMLElement>()
const onKey = (e: KeyboardEvent) => {
  if (e.key !== 'Escape') return
  held.value = false
  if (listening.value) emit('cancel')
  else emit('close')
}
onMounted(async () => { document.addEventListener('keydown', onKey); await nextTick(); sheet.value?.focus() })
onBeforeUnmount(() => document.removeEventListener('keydown', onKey))
</script>

<template>
  <div class="sheet-back" @click.self="emit('close')">
    <section ref="sheet" class="sheet" role="dialog" aria-modal="true" aria-labelledby="note-title" tabindex="-1">
      <h2 id="note-title" class="sheet-title">{{ t('note.title', { name: order.customer_name, quantity: order.quantity }) }}</h2>

      <p class="note-text" aria-live="polite">
        <span v-if="listening" class="interim">{{ state.live || t('voice.listening') }}</span>
        <template v-else-if="state.note">{{ state.note }}</template>
        <span v-else class="interim">{{ t('note.example') }}</span>
      </p>

      <button type="button" class="talkbar note-hold" :class="{ holding: listening }" :disabled="holdOff"
        :aria-pressed="listening" @pointerdown="down" @pointermove="move" @pointerup="release" @pointercancel="drop"
        @keydown="keydown" @keyup="keyup" @blur="drop" @contextmenu.prevent>
        <span class="mic"><MicIcon :size="26" /></span>
        <span>{{ t(!listening ? 'voice.hold' : held ? 'note.release' : 'note.tapDone') }}</span>
      </button>

      <p v-if="message" class="sheet-error" role="alert">{{ t(message) }}</p>

      <div class="sheet-actions note-actions">
        <button type="button" class="btn ghost" @click="emit('close')">{{ t('walkin.cancel') }}</button>
        <button v-if="state.note" type="button" class="btn ghost" :disabled="holdOff || listening" @click="emit('start')">
          {{ t('walkin.again') }}</button>
        <button type="button" class="btn primary" :disabled="disabled || !canSaveNote(state)" @click="emit('save')">
          {{ t(state.saving ? 'row.sending' : 'row.save') }}</button>
      </div>
    </section>
  </div>
</template>

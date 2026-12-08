import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import type { OrderRepo } from '../lib/orders'
import { createNoteSheet, type NoteState } from '../lib/noteSheet'
import type { RowResult } from '../lib/rowCommands'
import { listen, type RecognitionCtor } from '../lib/speech'

/**
 * Vue wrapper around the note sheet (spec v3.3). `off` is E7: no speech recognition, or the microphone is blocked,
 * either by the browser's permission or by a refusal heard while recording.
 */
export function useNoteSheet(repo: OrderRepo, speech: RecognitionCtor | null, onResult: (r: RowResult) => void) {
  const state = shallowRef<NoteState | null>(null)
  const off = ref(!speech)
  const micBlocked = () => { off.value = true }
  const sheet = createNoteSheet(repo, events => listen(speech!, events), s => (state.value = s), onResult,
    { onMicBlocked: micBlocked })

  let permission: PermissionStatus | null = null
  const read = () => { off.value = !speech || permission?.state === 'denied' }
  onMounted(async () => {
    try {
      permission = await navigator.permissions.query({ name: 'microphone' as PermissionName })
      permission.addEventListener('change', read)
      read()
    } catch { /* no Permissions API for the microphone: a refusal while recording turns the button off */ }
  })
  onBeforeUnmount(() => { permission?.removeEventListener('change', read); sheet.close() })

  return { state, off, sheet, micBlocked }
}

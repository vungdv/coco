// The note sheet flow (spec v3.3 Flow 1): record a note by voice, check it, save it on one order. Pure, unit tested.
import { retry, type Order, type OrderRepo } from './orders'
import type { RowResult } from './rowCommands'
import type { SpeechError, SpeechEvents } from './speech'

export const MAX_NOTE = 500
/** A note can be longer than a talk-bar command; this only stops a recording that was left on. */
export const MAX_RECORD_MS = 60_000

export type NoteOrder = Pick<Order, 'id' | 'customer_name' | 'quantity'>
export interface Recording { stop(): Promise<string>; abort(): void }
export type Listen = (events: SpeechEvents) => Recording

export interface NoteState {
  order: NoteOrder
  phase: 'idle' | 'listening' | 'finishing'
  note: string // the last note heard; kept when a later recording is cancelled or fails (E3, E4)
  live: string // the words of the recording in progress (M3)
  error: 'not_heard' | 'mic_blocked' | 'network' | 'conflict' | null
  saving: boolean
}

/** Characters as the database counts them. */
export const tooLong = (note: string) => [...note].length > MAX_NOTE
/** E5, E6. */
export const canSaveNote = (s: NoteState) => !!s.note && s.phase === 'idle' && !s.saving && !tooLong(s.note)

export function createNoteSheet(
  repo: Pick<OrderRepo, 'apply'>,
  listen: Listen,
  onChange: (state: NoteState | null) => void,
  onResult: (result: RowResult) => void,
  opts: { onMicBlocked?: () => void; now?: () => number; newId?: () => string; tries?: number; backoffMs?: number } = {},
) {
  const now = opts.now ?? (() => Date.now())
  const newId = opts.newId ?? (() => crypto.randomUUID())
  let state: NoteState | null = null
  let recording: Recording | null = null
  let take = 0  // bumped when a recording is dropped, so its late words are ignored
  let sheet = 0 // a save that finishes after its sheet was closed must not touch the next one
  let cap: ReturnType<typeof setTimeout> | undefined
  let last: { note: string; id: string } | null = null

  const set = (next: NoteState | null) => { state = next; onChange(state) }
  const patch = (p: Partial<NoteState>) => { if (state) set({ ...state, ...p }) }

  /** Stops listening and forgets what that recording heard. */
  function drop() {
    take++
    clearTimeout(cap)
    recording?.abort()
    recording = null
  }

  function open(order: NoteOrder) {
    drop()
    sheet++
    last = null
    set({ order, phase: 'idle', note: '', live: '', error: null, saving: false })
  }

  /** M7. */
  function close() {
    drop()
    sheet++
    last = null
    set(null)
  }

  function failed(e: SpeechError) {
    drop()
    patch({ phase: 'idle', live: '', error: e === 'denied' ? 'mic_blocked' : 'not_heard' }) // E4
    if (e === 'denied') opts.onMicBlocked?.() // E7
  }

  /** M3, M5: a new recording. Ignored while one is running or a save is in flight. */
  function start() {
    if (!state || state.saving || state.phase !== 'idle') return
    drop()
    const mine = take
    patch({ phase: 'listening', live: '', error: null })
    cap = setTimeout(finish, MAX_RECORD_MS)
    const r = listen({
      onText: (final, interim) => { if (mine === take) patch({ live: `${final} ${interim}`.trim() }) },
      onError: (e) => { if (mine === take) failed(e) },
    })
    if (mine === take) recording = r
    else r.abort() // it failed while starting
  }

  /** M4: the new note replaces the old one; hearing nothing keeps the old one (E4). */
  async function finish() {
    if (state?.phase !== 'listening' || !recording) return
    clearTimeout(cap)
    const mine = take
    patch({ phase: 'finishing' })
    const heard = (await recording.stop()).trim()
    if (mine !== take) return
    recording = null
    patch(heard ? { phase: 'idle', live: '', note: heard } : { phase: 'idle', live: '', error: 'not_heard' })
  }

  /** E3: slid left (or the touch was lost) while recording. */
  function cancel() {
    if (!state || state.phase === 'idle') return
    drop()
    patch({ phase: 'idle', live: '' })
  }

  /** M6, E9–E11. */
  async function save() {
    if (!state || !canSaveNote(state)) return
    const { order, note } = state
    // E9: saving the same note again reuses its id, so it replays instead of adding a second line
    const { id } = last?.note === note ? last : (last = { note, id: newId() })
    const mine = sheet
    patch({ saving: true, error: null })
    const answer = await retry(() => repo.apply({ orderId: order.id, op: 'note', quantity: null, note, commandId: id }),
      opts.tries ?? 3, opts.backoffMs ?? 400).catch(() => null)
    const at = now()
    const entry = { id, orderId: order.id, name: order.customer_name, op: 'note' as const, at: new Date(at).toISOString() }
    // a save that landed, or an order that is gone, is reported even if its sheet was closed
    if (answer?.status === 'created' || answer?.status === 'replayed') {
      onResult({ ...entry, state: 'done', total: answer.order?.quantity ?? order.quantity, delta: 0, doneAt: at })
    } else if (answer?.status === 'not_open' || answer?.status === 'no_open_order') {
      onResult({ ...entry, state: 'failed', error: 'not_open' }) // E10
    } else {
      if (mine === sheet) patch({ saving: false, error: answer ? 'conflict' : 'network' }) // E11
      return
    }
    if (mine === sheet) close()
  }

  return { open, close, start, finish, cancel, save, get state() { return state } }
}

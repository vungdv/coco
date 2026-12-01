import { afterEach, describe, expect, it, vi } from 'vitest'
import { translate } from '../i18n'
import { canSaveNote, createNoteSheet, MAX_RECORD_MS, type NoteState } from './noteSheet'
import { lineLabel, normalize, showLines, summarize } from './orders'
import { applyLocal, rowResultText, type ApplyResult, type RowCommand, type RowResult } from './rowCommands'
import type { SpeechEvents } from './speech'

const order = { id: 'o1', customer_name: 'Lê Hương', quantity: 7 }
const saved: ApplyResult = { status: 'created', order: { id: 'o1', quantity: 7 }, line: { quantity: 0 } }

function setup(answers: (ApplyResult | Error)[] = [saved]) {
  const sent: RowCommand[] = [], results: RowResult[] = []
  const mics: { events: SpeechEvents; say: string; aborted: boolean }[] = []
  const onMicBlocked = vi.fn()
  let ids = 0
  const sheet = createNoteSheet(
    { apply: async (c) => {
      sent.push(c)
      const a = answers.length > 1 ? answers.shift()! : answers[0]
      if (a instanceof Error) throw a
      return a
    } },
    (events) => {
      const mic = { events, say: '', aborted: false }
      mics.push(mic)
      return { stop: async () => mic.say, abort: () => { mic.aborted = true } }
    },
    () => {},
    r => results.push(r),
    { onMicBlocked, newId: () => `id${++ids}`, tries: 1, backoffMs: 0 },
  )
  /** Holds the button, speaks, lets go. */
  async function record(words: string) {
    sheet.start()
    mics.at(-1)!.say = words
    mics.at(-1)!.events.onText(words, '')
    await sheet.finish()
  }
  sheet.open(order)
  return { sheet, sent, results, mics, record, onMicBlocked, state: () => sheet.state as NoteState }
}

afterEach(() => vi.useRealTimers())

describe('recording a note (M2–M5)', () => {
  it('Given the sheet just opened, Then there is no note and Lưu is off (E6)', () => {
    const { state } = setup()
    expect(state().note).toBe('')
    expect(canSaveNote(state())).toBe(false)
  })
  it('Given the chef is holding the button, Then the words show as they come and Lưu is off (M3, E6)', () => {
    const { sheet, mics, state } = setup()
    sheet.start()
    mics[0].events.onText('ít', 'cơm')
    expect(state()).toMatchObject({ phase: 'listening', live: 'ít cơm' })
    expect(canSaveNote(state())).toBe(false)
  })
  it('Given the chef lets go, Then the note is shown for checking and nothing is sent yet (M4)', async () => {
    const { record, sent, state } = setup()
    await record('ít cơm không hành')
    expect(state()).toMatchObject({ phase: 'idle', note: 'ít cơm không hành', error: null })
    expect(canSaveNote(state())).toBe(true)
    expect(sent).toEqual([])
  })
  it('Given a misheard note, When recorded again, Then the new note replaces it (M5, S2)', async () => {
    const { record, state } = setup()
    await record('ít cơm mạnh')
    await record('ít cơm không hành')
    expect(state().note).toBe('ít cơm không hành')
  })
  it('Given a recording left on, Then it stops by itself and keeps what was heard', async () => {
    vi.useFakeTimers()
    const { sheet, mics, state } = setup()
    sheet.start()
    mics[0].say = 'giao sau 12h'
    await vi.advanceTimersByTimeAsync(MAX_RECORD_MS)
    expect(state()).toMatchObject({ phase: 'idle', note: 'giao sau 12h' })
  })
})

describe('when recording goes wrong (E3–E5, E7)', () => {
  it('Given a note, When the chef records and slides left, Then listening stops and the old note stays (E3, S4)', async () => {
    const { record, sheet, mics, state } = setup()
    await record('ít cơm')
    sheet.start()
    mics[1].events.onText('giao sau', '')
    sheet.cancel()
    expect(mics[1].aborted).toBe(true)
    mics[1].events.onText('giao sau 12h', '') // late words are ignored
    expect(state()).toMatchObject({ phase: 'idle', note: 'ít cơm', live: '' })
  })
  it('Given nothing was heard, Then the old note stays and the chef is asked to say it again (E4)', async () => {
    const { record, state } = setup()
    await record('ít cơm')
    await record('')
    expect(state()).toMatchObject({ note: 'ít cơm', error: 'not_heard' })
    expect(canSaveNote(state())).toBe(true)
  })
  it('Given a speech error, Then the old note stays with the same message (E4)', async () => {
    const { record, sheet, mics, state } = setup()
    await record('ít cơm')
    sheet.start()
    mics[1].events.onError('failed')
    expect(state()).toMatchObject({ phase: 'idle', note: 'ít cơm', error: 'not_heard' })
    expect(mics[1].aborted).toBe(true)
  })
  it('Given the microphone is refused, Then the app is told, so Ghi chú turns off (E7)', () => {
    const { sheet, mics, state, onMicBlocked } = setup()
    sheet.start()
    mics[0].events.onError('denied')
    expect(state().error).toBe('mic_blocked')
    expect(onMicBlocked).toHaveBeenCalledOnce()
  })
  it('Given a note over 500 characters, Then Lưu is off; exactly 500 can be saved (E5)', async () => {
    const { record, sheet, sent, state } = setup()
    await record('ơ'.repeat(501))
    expect(canSaveNote(state())).toBe(false)
    await sheet.save()
    expect(sent).toEqual([])
    await record('ơ'.repeat(500))
    expect(canSaveNote(state())).toBe(true)
  })
})

describe('saving (M6, M7, E9–E11)', () => {
  it('Given a checked note, When Lưu, Then it is sent, the sheet closes and the result bar says so (M6, S1)', async () => {
    const { record, sheet, sent, results } = setup()
    await record('ít cơm không hành')
    await sheet.save()
    expect(sent).toEqual([{ orderId: 'o1', op: 'note', quantity: null, note: 'ít cơm không hành', commandId: 'id1' }])
    expect(sheet.state).toBeNull()
    expect(results).toMatchObject([{ op: 'note', state: 'done', total: 7 }])
    expect(rowResultText(results[0], (k, p) => translate('vi', k, p)).title).toBe('Đã ghi chú cho Lê Hương')
  })
  it('Given Lưu is tapped twice, Then one save is sent (E9)', async () => {
    const { record, sheet, sent } = setup()
    await record('ít cơm')
    await Promise.all([sheet.save(), sheet.save()])
    expect(sent).toHaveLength(1)
  })
  it('Given a failed save, Then the sheet keeps the note, and saving again reuses the same id (E9, E11)', async () => {
    const { record, sheet, sent, state } = setup([new Error('network'), saved])
    await record('ít cơm')
    await sheet.save()
    expect(state()).toMatchObject({ note: 'ít cơm', error: 'network', saving: false })
    await sheet.save()
    expect(sent.map(c => c.commandId)).toEqual(['id1', 'id1'])
  })
  it('Given a failed save, When a different note is recorded, Then it gets a new id', async () => {
    const { record, sheet, sent } = setup([new Error('network'), saved])
    await record('ít cơm')
    await sheet.save()
    await record('giao sau 12h')
    await sheet.save()
    expect(sent.map(c => c.commandId)).toEqual(['id1', 'id2'])
  })
  it('Given the order was delivered or deleted meanwhile, Then the sheet closes with a warning (E10, S7)', async () => {
    const { record, sheet, results } = setup([{ status: 'not_open', order: null, line: null }])
    await record('ít cơm')
    await sheet.save()
    expect(sheet.state).toBeNull()
    expect(results).toMatchObject([{ state: 'failed', error: 'not_open' }])
    expect(rowResultText(results[0], (k, p) => translate('vi', k, p)).title).toBe('Đơn đã giao hoặc đã xoá')
  })
  it('Given Huỷ while recording, Then listening stops and nothing is saved (M7)', () => {
    const { sheet, mics, sent } = setup()
    sheet.start()
    sheet.close()
    expect(mics[0].aborted).toBe(true)
    expect(sheet.state).toBeNull()
    expect(sent).toEqual([])
  })
})

describe('the note on the order (D5, demo math)', () => {
  const five = normalize({
    id: 'o1', customer_name: 'Lan', delivery_date: '2026-12-02', delivered: false, delivered_at: null,
    created_at: '2026-12-01T01:00:00Z',
    lines: [{ id: 'z1', op: 'add', quantity: 5, requested_quantity: 5, message: '5 suất', placed_at: '2026-12-01T01:00:00Z' }],
  })
  const note: RowCommand = { orderId: 'o1', op: 'note', quantity: null, note: 'ít cơm', commandId: 'c1' }
  const at = '2026-12-01T02:00:00Z'

  it('Given an order of 5, When a note is added, Then the counts are the same and the row lists 📝 (S11)', () => {
    const { orders, result } = applyLocal([five], note, at)
    expect(result.status).toBe('created')
    expect(summarize(orders)).toEqual(summarize([five]))
    expect(showLines(orders[0])).toBe(true)
    expect(orders[0].lines.map(l => `${lineLabel(l)} ${l.message}`)).toEqual(['+5 5 suất', '📝 ít cơm'])
  })
  it('Given the same command again, Then it is a replay; with other text, a conflict (S9)', () => {
    const { orders } = applyLocal([five], note, at)
    expect(applyLocal(orders, note, at).result.status).toBe('replayed')
    expect(applyLocal(orders, { ...note, note: 'khác' }, at).result.status).toBe('conflict')
  })
})

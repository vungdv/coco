// Voice commands in Supabase (ADR-0026): a command is an event in the restaurant's voice queue, made by the database
// (`send_voice_command`), and the Assistant's answer arrives as an event on the chef's own reply queue. Row level
// security shows the board only that queue; the filters below only narrow what it asks for.
import { liveChannel, supabase } from './supabase'
import { withTimeout } from './orders'
import { commandFromReply, REPLY_QUEUE_PREFIX, type ReplyRow } from './voiceReply'
import type { VoiceCommand, VoiceRepo } from './voice'

const REPLY_COLUMNS = 'queue,type,subject,data'

export const supabaseVoiceRepo: VoiceRepo = {
  async send(transcript, delivery_date) {
    const { data, error } = await withTimeout(
      supabase!.rpc('send_voice_command', { p_transcript: transcript, p_delivery_date: delivery_date }))
    if (error) throw error
    return data as VoiceCommand
  },
  async get(ids) {
    const { data, error } = await withTimeout(supabase!.from('event_queue').select(REPLY_COLUMNS)
      .like('queue', `${REPLY_QUEUE_PREFIX}%`).in('subject', ids))
    if (error) throw error
    return (data as ReplyRow[]).flatMap(r => commandFromReply(r) ?? [])
  },
  async dismiss(id) {
    const { data, error } = await withTimeout(supabase!.rpc('cancel_voice_command', { p_id: id }))
    if (error) throw error
    return data === true
  },
  subscribe(onChange) {
    return liveChannel('voice_replies', ch => ch.on('postgres_changes',
      { event: 'INSERT', schema: 'public', table: 'event_queue' }, e => {
        const c = commandFromReply(e.new as ReplyRow)
        if (c) onChange(c)
      }))
  },
}

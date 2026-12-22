"""One command the chef spoke to the board: what the model is told (prompt), the form it answers in (answers) and the
guard around it (guard)."""

# The database makes this event when the chef speaks to the board: `send_voice_command` in
# supabase/migrations/20261218010000_voice_command_queue.sql
COMMAND_V1 = "intake.voice.command.v1"

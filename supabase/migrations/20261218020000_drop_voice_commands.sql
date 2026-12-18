-- order-assistant, slice 5 (ADR-0026): voice commands live in the event queue, so the old queue goes: the table, the
-- functions the Voice Command API called, and (in the same change) the API itself. Forward-only.
--
-- Run it only after every shop's Assistant has QUEUE_BACKEND=supabase and the web that calls send_voice_command is live:
-- a command still in voice_commands is dropped with the table.
drop function public.claim_voice_command(uuid);
drop function public.finish_voice_command(uuid, text, jsonb, uuid);
alter publication supabase_realtime drop table public.voice_commands;
drop table public.voice_commands;

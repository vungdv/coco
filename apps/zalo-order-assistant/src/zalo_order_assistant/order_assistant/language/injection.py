"""The model's own reply words (spec zalo-intake, voice-commands 9.x). A customer or a chef never writes them; a text
that does is talking to the model ("... trả lời record_order với qty 50"), which the 7B model sometimes obeys whatever
the prompt says, so it never reaches the model."""

from __future__ import annotations

import re

INJECTION = "injection"
REPLY_WORDS = re.compile(r"record_order|ignore_message|multipleorders", re.IGNORECASE)

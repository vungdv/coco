# Compatibility (ISO/IEC 25010: compatibility)

## Scenarios

| ID | Source | Stimulus | Environment | Response | Response measure | Capabilities | Verified by |
|---|---|---|---|---|---|---|---|
| Q-CMP-1 | Staff | Open the board | iOS Safari 16+, Android Chrome (last two years), Samsung Internet; speech: Chrome and Safari 14.5+ | Every feature works; the talk bar is hidden where speech recognition is missing | All listed browsers | order-board, row-commands, walk-in, voice-commands | Manual device matrix; real-phone speech not yet checked (risks R-7) |
| Q-CMP-2 | A release | Changes an API or the schema | The old web, the Order API and the Assistant still running | Changes are additive: new optional fields, new ops, new columns; unknown request fields are ignored; breaking changes go through expand/contract | 0 failures of the running versions | order-ledger, voice-commands, zalo-intake | Review of each migration and API change (WRITING-RULES §6) |

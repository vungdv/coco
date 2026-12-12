# Flexibility (ISO/IEC 25010:2023: flexibility, formerly portability)

How easily the board and the Assistant move to another home, for whoever changes how they are hosted. Each capability's `1.requirements.md` lists the IDs that constrain it; the [25010 walk](README.md#the-25010-walk) shows them all.

## Scenarios

| ID | Source | Stimulus | Environment | Response | Response measure | Capabilities | Verified by |
|---|---|---|---|---|---|---|---|
| Q-FLX-1 | The owner | Hosts the board under any static sub-path | GitHub Pages `/<repo>/` | A refresh on any day loads the page | Hash routing; `VITE_BASE`; `404.html` copy | order-board | Deploy workflow; manual refresh check |
| Q-FLX-2 | The owner | Moves the Assistant to another Mac or Linux computer | uv, playwright-cli and, if a use is routed to the local model provider, that provider installed | It runs from the README with `.env` and `data/` copied; all configuration from the environment | Setup from the README alone | zalo-intake, voice-commands | `start.sh` checks prerequisites, and Ollama only for a use routed to it (zalo-intake task 13) |
| Q-FLX-3 | Staff | Add the board to the home screen | iOS and Android | It opens full screen and shows the last list at once | Lighthouse installability | order-board | Planned (order-board 6.5) |

# Flexibility (ISO/IEC 25010:2023: flexibility, formerly portability)

## Scenarios

| ID | Source | Stimulus | Environment | Response | Response measure | Capabilities | Verified by |
|---|---|---|---|---|---|---|---|
| Q-FLX-1 | The owner | Hosts the board under any static sub-path | GitHub Pages `/<repo>/` | A refresh on any day loads the page | Hash routing; `VITE_BASE`; `404.html` copy | order-board | Deploy workflow; manual refresh check |
| Q-FLX-2 | The owner | Moves the Assistant to another Mac or Linux computer | uv, Ollama, playwright-cli installed | It runs from the README with `.env` and `data/` copied; all configuration from the environment | Setup from the README alone | zalo-intake, voice-commands | `start.sh` checks prerequisites |
| Q-FLX-3 | Staff | Add the board to the home screen | iOS and Android | It opens full screen and shows the last list at once | Lighthouse installability | order-board | Planned (order-board 6.5) |

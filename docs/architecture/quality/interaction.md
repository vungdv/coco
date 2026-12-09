# Interaction capability (ISO/IEC 25010:2023: interaction capability, including accessibility)

How easily staff use the product on a phone, for whoever builds a screen. Each capability's `1.requirements.md` lists the IDs that constrain it; the [25010 walk](README.md#the-25010-walk) shows them all.

Baseline: [WCAG 2.2](https://www.w3.org/TR/WCAG22/) level AA. Primary use: a phone in one hand, in the kitchen or on delivery.

## Scenarios

| ID | Source | Stimulus | Environment | Response | Response measure | Capabilities | Verified by |
|---|---|---|---|---|---|---|---|
| Q-INT-1 | Staff | Read the board | Bright light or dark mode | Readable text; system colour scheme and reduced motion honoured | Contrast ≥ 4.5:1 (WCAG 1.4.3); body text ≥ 16 px, labels ≥ 12 px | order-board | Manual axe audit; not in CI (risks TD-6) |
| Q-INT-2 | Staff | Tap a checkbox, button or tray button | Phone, busy hands | The target is hit | Targets ≥ 44 × 44 px with ≥ 8 px spacing (above WCAG 2.5.8) | order-board, row-commands, walk-in, voice-commands | Review; tray buttons 72 px |
| Q-INT-3 | Staff | Focus an input, tap quickly | iOS Safari, Android Chrome | No zoom on focus, no tap delay, no sideways scroll | Inputs ≥ 16 px; `touch-action: manipulation`; no horizontal overflow at 360–1280 px | order-board | Manual |
| Q-INT-4 | Staff | Use the board one-handed | Phone with a notch and a browser toolbar | Main actions reachable; header not clipped; last row fully visible | Safe areas, `100dvh` | order-board | Manual |
| Q-INT-5 | A keyboard or screen-reader user | Needs a row command or the delivered tick | Any | Every gesture has a button alternative; checkboxes are real inputs with labels | WCAG 2.5.1, 4.1.2 | order-board, row-commands | Review (`Lệnh cho {name}` button) |
| Q-INT-6 | Staff | Use the board in Vietnamese or English | Any | Diacritics render; dates follow the language in Vietnam time; order data is never translated | 100 % of UI strings in both languages | order-board | `i18n.test.ts` |
| Q-INT-7 | The chef or a customer | Makes a mistake (misheard name, accidental swipe, unclear message) | Any | The system refuses or asks rather than changing the wrong order: strict name matching, confirmation taps for cancel and delete, code checks on model answers | 0 wrong actions on the voice fixture set | row-commands, walk-in, voice-commands, zalo-intake | `rowCommands.test.ts` (confirmation), `test_voice_accuracy_llm.py` |

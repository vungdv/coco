# ADR-0008: Speech to text runs in the browser

- Status: Accepted
- Date: 2026-11-28 (from spec v3 E1)

## Context and problem statement

The chef speaks Vietnamese in a noisy kitchen. The shop's systems should not store audio.

## Considered options

1. The browser's Web Speech API (`lang = vi-VN`, interim results).
2. Upload audio to a speech service or to the shop's computer.

## Decision outcome

Option 1, as tried in the voice-to-text spike. The server only receives text.

### Consequences

- Good: no audio upload or storage; works on Chrome (Android, desktop) and Safari (iOS 14.5 and later).
- Bad: the browser sends the audio to Google or Apple (Q-SEC-7). Browsers without speech recognition get no talk bar; a blocked microphone gets a typed box.
- Bad: accuracy on real phones in the kitchen is not yet verified (risks R-7).

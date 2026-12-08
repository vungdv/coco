# ADR-0011: Read the Zalo group through Zalo Web with browser automation, read only

- Status: Accepted
- Date: 2026-11-23 (from Assistant spec v1 §2.3, R1, R4)

## Context and problem statement

Customers post in a Zalo group. Zalo offers no API to read a personal account's group chat.

## Decision outcome

A headed Chrome with a persistent profile (`playwright-cli`) opens Zalo Web, searches the configured group, and an in-page script reads the messages. All selectors are in `selectors.json`. The Assistant never sends anything and reads every 2 s.

### Consequences

- Good: works with the shop's existing account; the QR login is needed once.
- Bad: Zalo can change its page at any time (`SELECTOR_DRIFT`, risks R-1); automating Zalo Web may break its terms (risks R-2), a risk the owner accepts.

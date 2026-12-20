# ADR-0036: The Zalo login QR code is a latest value in Supabase

- Status: Proposed
- Date: 2026-12-20
- Amends: [ADR-0035](0035-the-zalo-reader-talks-to-the-event-queue-only.md) (the reader talks to the event queue only), [ADR-0011](0011-read-zalo-through-zalo-web.md) (the QR login is done once, in a Chrome window)

## Context and problem statement

The Zalo reader runs Zalo Web in Chrome. To log in, someone must scan a QR code with the shop's phone, and today that means starting the reader with `BROWSER_HEADED=true`, scanning in the window, and starting it again headless. Zalo Web also logs the reader out from time to time, and then the reader only publishes `LOGIN_REQUIRED` and waits. The reader's computer may be in the kitchen's back room, with nobody looking at its screen. The chef holds the phone and the order book.

We want the reader to log in with no screen: when it needs a login, it captures the QR code, stores it in Supabase, and the order book shows it to the chef (a later change). We decide where the QR code lives and how the reader writes it.

## Decision drivers

- **The reader needs no screen.** The login must work headless, at the first start and after every log-out.
- **The chef sees the code that is valid now**, and never an old one.
- **Standard interfaces** (AGENTS.md P1): a REST call with the restaurant's API key, as the reader already uses; Realtime and Row Level Security (RLS) for the staff side, as the board already uses.
- **One bounded context** (AGENTS.md P2): the reader writes, the board reads later, through a published contract.
- **The code is a short-lived login credential**: only the restaurant's staff may see it, and it must not stay after use.

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Publish the QR code as an event to a queue (`reader.login-qr`) | A queue is a stream that is consumed and erased ([ADR-0023](0023-the-queue-is-a-standard-queue-and-the-worker-owns-its-state.md)). The board needs the one value that is valid now, not a list of the old ones, and staff can read only their own reply queue |
| **2. A table with one row per restaurant, replaced by the reader and read by staff** | **Chosen** |
| 3. Keep `BROWSER_HEADED` and a remote desktop | Someone must open the computer's screen for each log-out |

## Decision outcome

Option 2. Requirements: [preorder](../../specs/preorder/1.requirements.md) story 10. Design: [headless login](../../specs/preorder/2.design-headless-login.md).

- **A table, not a queue.** `zalo_login_qr` holds at most one row for each restaurant: the QR image as text (a PNG data URL), when it was captured and when it stops being valid. The reader replaces the row when Zalo shows a new code, and deletes it when the login works.
- **The reader writes through a REST call, with its own API key.** `PUT` replaces the row, `DELETE` removes it ([ADR-0016](0016-multi-tenant-in-one-database.md): the restaurant comes from the key). The call is a second small port of the reader, beside `EventQueue`. This amends ADR-0035: the reader still never reads from the queue, but it now has one more thing to talk to.
- **Staff read it by RLS and Realtime.** The table is readable by the members of its restaurant and by no one else. The board shows the code when a row exists and has not expired. The board is a later change, in [order-board](../../specs/order-board/1.requirements.md), through this contract.
- **The reader's state event is unchanged.** `LOGIN_REQUIRED` still tells the owner that a login is needed; the QR code is stored separately and never travels in an event.
- **The code is never logged**, and it expires. A row the reader did not delete (it crashed) is ignored by the board after its expiry and replaced at the next login.

## Consequences

- Good: the first login and every re-login need no screen on the reader's computer.
- Good: the board needs one `select` and one Realtime subscription, no queue consumer.
- Good: a failed write loses nothing that matters: the next capture replaces it, so the reader does not wait or retry in a loop.
- Bad: one more table, one more Edge Function and one more thing the reader's key may do, so [Q-SEC-11](../quality/security.md) and a pgTAP isolation test are needed.
- Bad: the QR image is a credential for the minutes it is valid, and it is stored in the cloud. The risk is [R-12](../risks.md).
- Bad: the reader's selector for the QR element and Zalo's QR lifetime are not verified on live Zalo Web yet (slice 3 of the [tasks](../../specs/preorder/3.tasks.md)).

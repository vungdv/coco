# Row commands — spec v4
[spec v1](spec.md), [spec v2](spec.v2.md) and [spec v3](spec.v3.md) still hold unless this document replaces them.

## 1. Problems
- **Fix an order.** The Assistant read the wrong number from a Zalo message, so the chef wants to correct the order.
- **Change an order.** A customer pre-ordered on Zalo, then comes in and changes it by talking to the chef.

v3 solves these by voice, but the chef has to **say the customer's name exactly**. Zalo names are hard to say and hard to recognise: "Mút Xốp Năm Phương đổi lại thành 4 suất" comes back as "Mút xốp 5 phương", so strict matching (v3 E7) fails with `not_found`. When the order is already on screen, the chef shouldn't have to name it, or speak at all.

## 2. Goal
The chef **slides an order row to the left** to show its commands:
- **Sửa** (update): the chef sets the new number of portions.
- **Huỷ** (cancel) the order, after a confirmation.
- **Xoá** (delete) the order, after a confirmation.

The app turns each command into an existing Order op: **Sửa → `set N`** and **Huỷ → `cancel`** (spec v2 §2), and **Xoá → `delete`** (spec v3 E8). It applies to **that row's order**. There is no voice and no name matching. The result shows in the v3 result bar within about 1 s.

New walk-in orders still use the v3 talk bar.

**Non-goals (v4):** voice in row commands, commands on delivered orders (v2 non-goal), undo, editing a single line, renaming or merging customers, prices.

## 3. Decisions
| # | Decision | Why |
|---|---|---|
| F1 | The target is the **row's `order_id`**, chosen by touch. The command never carries a name. | This removes the cause of the problem: no name recognition, no `not_found` and no `ambiguous`. |
| F2 | Sửa always sends **`set N`**, the number the chef picked. The app doesn't work out `add` or `reduce` itself. | The chef thinks in "how many now", and `set` is exactly that. The stored line still shows the delta (v2 §2: `=4`, delta −3). |
| F3 | The web applies the command through a staff RPC, **`apply_order_command`** (`POST /rest/v1/rpc/apply_order_command`, the staff JWT, `security definer`). It calls `place_order_line` for that order's `customer_id` and `delivery_date`. This **replaces v3 E2 for row commands only**: free-text talk-bar commands still go through `voice_commands` and the Assistant. | The target and the op are already structured, so the Assistant adds nothing but latency and a dependency on a machine that may be off (v3 E10). The ledger, locking and math stay in one place (`place_order_line`). This uses the same path as the existing `set_delivered()` RPC (PostgREST with the Supabase JWT), so there is no new auth. |
| F4 | Each call carries a client-generated `command_id` (uuid), stored as `external_id` with `source = 'staff'` and an empty `message`. | A double tap or a network retry is a replay (`200`, v2 D4), not a second line. |
| F5 | `order_lines` gains `created_by uuid null` (→ `auth.users`), set to `auth.uid()` by the RPC. The Order API leaves it null. | Staff can now change orders directly, so the ledger records who did it. It is additive, so v2 and v3 callers are unchanged. |
| F6 | **Huỷ and Xoá need a confirmation**: the first tap turns the button into *Huỷ?* / *Xoá?* for 3 s, and the second tap applies it. Sửa is confirmed by its *Lưu* button. | A swipe and a tap are easy to do by accident with busy hands. This answers v3 Q2 for row commands. |
| F7 | The RPC refuses a delivered or deleted order (`not_open`, nothing stored). Sửa is allowed on a **cancelled** order (total 0), so `set 3` brings it back (v2 V10). Huỷ is hidden on a cancelled order. | Delivered food can't be changed (v2 D2, D6). A cancelled order is still the customer's open order. |
| F8 | Row commands are disabled offline and while a command for that row is in flight. | Like the delivered checkbox (v1). No offline write queue. |

## 4. Flow
```
Chef ──slide row left──▶ tray: [Sửa] [Huỷ] [Xoá]
  Sửa → sheet: − N + → Lưu   → apply(order_id, op: set, quantity: N)
  Huỷ → Huỷ?                 → apply(order_id, op: cancel)
  Xoá → Xoá?                 → apply(order_id, op: delete)

web: POST /rest/v1/rpc/apply_order_command {p_order_id, p_op, p_quantity, p_command_id}   (staff JWT)
  DB: load the order (must be undelivered, not deleted) → place_order_line(delivery_date, op, quantity,
      customer_name, customer_id, source: staff, external_id: command_id, created_by: auth.uid())
  ← {status, order, line}

web: the result bar shows ✓ "Lê Hương = 4 suất (từ 7)"; Realtime on orders updates the row in every tab.
```

## 5. Data model
### `order_lines` (additive)
- `created_by uuid null references auth.users`. It is null for lines from the Order API and for every existing line.
- `source` gains the value `staff` (it's free text, so no constraint changes).

### `place_order_line` (additive)
- It gains a trailing `p_created_by uuid default null`, written in the `INSERT` of the line. Lines are never updated, so immutability (v2 D3, V13) holds without exceptions. Existing callers are unchanged. A replay returns the stored line unchanged.

### `apply_order_command` (new function)
```
apply_order_command(p_order_id uuid, p_op text, p_quantity int, p_command_id uuid)
  returns jsonb   -- the place_order_line shape: {status, order, line}
```
- `security definer`, `set search_path = public`. `grant execute` to `authenticated` only.
- `p_op` ∈ `set | cancel | delete`. `set` needs `p_quantity` ≥ 0. `cancel` and `delete` need it null. Anything else raises `22023` (invalid parameter).
- Order not found, delivered, or `deleted_at` set → `{status: 'not_open'}`, nothing stored.
- Otherwise it calls `place_order_line(…, source => 'staff', external_id => p_command_id::text, message => '', created_by => auth.uid())`. The per-(customer, day) advisory lock there serialises it with Zalo messages and v3 commands (v2 V12).

### Migration (forward-only)
`20261130000000_staff_order_commands.sql`: add `order_lines.created_by`, replace `place_order_line` with the `p_created_by` version, and create `apply_order_command` and its grant.

## 6. APIs
- **Staff RPC** (new): `POST /rest/v1/rpc/apply_order_command`, `Authorization: Bearer <staff JWT>`. This is PostgREST, so transport errors are PostgREST's JSON (as for `set_delivered`). Business outcomes come back in the body: `status` ∈ `created | replayed | conflict | no_open_order | not_open`.
- **Order API** and **Voice Command API**: unchanged.

## 7. UI
Mockups: to do (row C: C1 tray open, C2 Sửa sheet, C3 Huỷ? / Xoá? confirmation).

### 7.1 Slide to reveal
- Dragging a row left by more than 40 px opens a **tray** of three 72 px buttons on its right edge: **Sửa** (`--accent`), **Huỷ** (amber) and **Xoá** (red). Releasing past 40 px snaps it open, and less snaps it shut.
- The direction locks after 10 px: a mostly vertical drag scrolls the list and never opens the tray.
- Only one tray is open at a time. Sliding right, tapping outside, scrolling or changing the date closes it.
- A tap on the row still expands its lines (v1). The checkbox is unchanged.
- Delivered rows don't slide (F7). On a cancelled row the Huỷ button is hidden.
- Keyboard and screen readers: each row has a *Lệnh cho {name}* button (visible on focus) that opens the same tray. The tray buttons are ordinary `<button>`s.

### 7.2 Sửa sheet
A bottom sheet over the talk bar:
- The header shows the name and the current total: *Lê Hương · đang 7 suất*.
- A big number with **−** and **+** starts at the current total. It never goes below 0, and a tap on the number opens the numeric keypad (`inputmode="numeric"`, 0–999).
- The line under it previews the result: *= 4 suất (từ 7)*. Choosing 0 shows *= 0 · đơn sẽ bị huỷ*.
- **Lưu** applies `set N`. It is disabled while N equals the current total. **Đóng** closes the sheet without sending anything.

### 7.3 Huỷ, Xoá
- The first tap turns the button into *Huỷ?* / *Xoá?* (wider, with a 3 s countdown ring). A second tap applies the command. After 3 s, or on any other touch, it reverts and nothing is sent.
- Then ✓ *Đã huỷ đơn Lê Hương* (the row stays, muted) or ✓ *Đã xoá đơn Lê Hương* (the row disappears).

### 7.4 Feedback
- The command uses the v3 result bar (*Đang gửi…* → ✓ or ⚠). There is no *Trợ lý đang xử lý* state.
- ⚠ messages: `not_open` or `no_open_order` → *Đơn đã giao hoặc đã xoá*; a network error → *Không gửi được, thử lại* (the retry reuses the same `command_id`). A ⚠ stays until it is dismissed.
- The changed row is highlighted, as with v3 results. A `staff` line has no icon.
- In demo mode `demoRepo` applies the command locally with the same math.

**Open questions**
- **Q1.** Should the confirmation be the second tap (proposed: fast, one thumb), or a modal dialog with *Huỷ đơn* / *Không*?

## 8. Scenarios (Given/When/Then)
v1, v2 and v3 scenarios still apply.

**Commands**
- **R1 – Update.** Given Mút Xốp Năm Phương's open order is 7 (from Zalo), When the chef slides the row, taps Sửa, sets 4 and taps Lưu, Then a `=4` line (delta −3, `source = staff`, `created_by` = the chef) and total 4 on the same order.
- **R2 – Update up.** Given total 4, When Sửa → 6 → Lưu, Then a `=6` line (delta +2) and total 6.
- **R3 – Update to 0.** Given total 6, When Sửa → 0 → Lưu, Then total 0 and the row shows as cancelled.
- **R4 – No change.** Given total 4, When Sửa shows 4, Then Lưu is disabled and nothing can be sent.
- **R5 – Cancel needs a confirmation.** Given total 5, When the chef taps Huỷ once and waits 3 s, Then nothing changes. When they tap Huỷ then Huỷ?, Then total 0 and the row shows as cancelled.
- **R6 – Delete needs a confirmation.** When the chef taps Xoá once and waits 3 s, Then nothing changes. When Xoá then Xoá?, Then the row disappears, the counts drop, and its lines are still in `order_lines`.
- **R7 – Revive a cancelled order.** Given a cancelled order, Then the tray has no Huỷ. When Sửa → 3 → Lưu, Then total 3 and it is no longer cancelled.
- **R8 – Delivered.** Given a delivered order, Then its row doesn't slide. Given it is delivered in another tab while the tray is open, When the chef confirms Huỷ, Then `not_open`, nothing is stored, and ⚠ *Đơn đã giao hoặc đã xoá*.
- **R9 – Concurrent with Zalo.** Given a row command and a Zalo `reduce` for the same customer arrive at once, Then they apply one after the other (v2 V12).

**Safety**
- **R10 – Idempotent retry.** Given the RPC stored a line but the response was lost, When the web retries with the same `command_id`, Then `replayed` and still one line. The same `command_id` with another quantity → `conflict`, nothing stored.
- **R11 – Auth.** Given anon, Then `apply_order_command` is denied. Given a staff user, Then they can apply commands but still cannot insert, update or delete `order_lines` directly. Order API lines have `created_by` null.
- **R12 – Bad input.** When `op = add`, or `set` without a quantity, or `cancel` with one, Then the RPC raises and nothing is stored.
- **R13 – Immutability kept.** When anyone issues an `UPDATE` on a line (including `created_by`), Then it is rejected (v2 V13).

**Gestures**
- **R14 – Slide, don't scroll.** When the chef drags a row 60 px left, Then the tray opens. When they drag mostly down, Then the list scrolls and no tray opens. When another row is slid, Then the first tray closes.
- **R15 – Offline and double tap.** Given offline, Then the tray buttons are disabled. When Lưu or Huỷ? is tapped twice quickly, Then one call is sent and one line is stored.

## 9. Plan
| Step | Scope (one bounded context each) | Done when |
|---|---|---|
| 1. Backend: staff command RPC | The migration (§5). pgTAP in `supabase/tests/order_commands.sql`. | R1–R3, R5–R13 pass at the SQL level. v2 and v3 tests green. |
| 2. Web: tray, Sửa sheet, confirmation | The swipe state machine and the confirmation timer (pure, `web/src/lib/rowCommands.ts`), `OrderRepo.apply(...)` (Supabase and demo), `RowTray.vue`, `EditSheet.vue`, result bar wiring. Vitest for the direction lock and thresholds, the 3 s confirmation, stepper bounds, the disabled Lưu, and the `status` → message mapping. | R1–R8, R14, R15 pass in the browser against a local stack. Demo mode shows the whole flow. |

Both steps are in this repo. The Assistant is not changed.

Rollout: step 1 is additive (the old web, the Order API and the Assistant keep working): `supabase db push`. Then merge step 2, and CI deploys the web. No feature flag is needed.

## 10. Results
**Steps 1 and 2 (2026-11-30), local stack.**
- Tests: pgTAP 108/108 (`supabase/tests/order_commands.sql`, 33 new: R1–R3, R5–R8, R10–R13), Deno 28/28, web Vitest 81/81 (`web/src/lib/rowCommands.test.ts`, 28 new), type check and build (42.2 KB gzipped).
- Browser (Playwright, Chromium 390×844, vi-VN) against the local stack, with a staff user and the DB checked after each step: R1, R2, R4–R8, R14 behaved as written (22 checks). In the R8 race the tray closed through Realtime before the tap could be sent, which is the better outcome. R9 relies on the existing advisory lock (v2 V12). R15 is covered by Vitest.
- Fixed on the way: the confirmation timer called `setTimeout` as a method of another object, which browsers reject ("Illegal invocation"). Unit tests in Node didn't catch it; the browser run did.
- The pure web code is `web/src/lib/rowCommands.ts` (gestures, confirmation, stepper, outcome, demo math) and `web/src/lib/rowTracker.ts` (in-flight commands), not `rowCommands.ts` alone as §9 says.
- Not verified: real touch gestures on a phone (Chrome Android, iOS Safari).

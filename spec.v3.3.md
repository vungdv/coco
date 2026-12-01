# Order notes — spec v3.3
[spec v1](spec.md), [spec v2](spec.v2.md), [spec v3](spec.v3.md), [spec v3.2](spec.v3.2.md) and [spec v4](spec.v4.md) still apply, except where this spec says otherwise.

## 1. Problem
After a pre-order, customers often add a note, like *ít cơm* or *giao sau 12h*. They say it at the restaurant or send it as another Zalo message. Right now we can't save a note on an order that already exists.

## 2. Goal
Save a note on an existing order without changing the number of portions. Notes come in two ways:
1. **The chef says it:** swipe the order left and record the note by voice.
2. **The customer sends it on Zalo:** another message after their pre-order.

A note is saved as a new order line that has the note as its message and changes the total by 0. The row shows it under the order's other messages.

## 3. Main flows

### Flow 1: the chef records a note
```mermaid
sequenceDiagram
  actor Chef
  participant Web as Web app
  participant DB as Supabase DB

  Chef->>Web: Swipe the order left
  Web-->>Chef: 🎤 Ghi chú · Sửa · Huỷ · Xoá
  Chef->>Web: Tap 🎤 Ghi chú
  Web-->>Chef: Note sheet with Giữ để nói
  loop Until the note is right
    Chef->>Web: Hold Giữ để nói, speak, let go
    Web-->>Chef: The note it heard + Lưu · Nói lại · Huỷ
  end
  Chef->>Web: Tap Lưu
  Web->>DB: apply_order_command(order, op: note, note)
  DB-->>Web: saved
  Web-->>Chef: ✓ Đã ghi chú cho Lê Hương
```

- **M1.** When the chef swipes an order left, the app shows a **🎤 Ghi chú** (Note) button before **Sửa**.
- **M2.** When the chef taps **🎤 Ghi chú**, the app opens the note sheet. It shows the customer and the total (*Lê Hương · 7 suất*), a big **Giữ để nói** (Hold to talk) button and **Huỷ** (Cancel). There is no text box: the note is only spoken.
- **M3.** While the chef holds **Giữ để nói**, the app listens in Vietnamese and shows the words as they come.
- **M4.** When the chef lets go, the app shows the note it heard, with **Lưu** (Save), **Nói lại** (Record again) and **Huỷ**. Nothing is saved yet.
- **M5.** When the chef taps **Nói lại**, or holds the button again, the app records a new note. The new note **replaces** the old one.
- **M6.** When the chef taps **Lưu**, the app saves the note on that order and closes the sheet. The result bar shows ✓ *Đã ghi chú cho Lê Hương* within 1 second. The total doesn't change.
- **M7.** When the chef taps **Huỷ**, or taps outside the sheet, the app closes it and saves nothing.

### Flow 2: the customer sends another Zalo message
```mermaid
sequenceDiagram
  actor Customer
  participant Reader as Zalo reader
  participant API as Order API
  participant DB as Supabase DB

  Customer->>Reader: "Em đặt 5 suất"
  Reader->>API: op: add, quantity: 5
  API->>DB: new order, total 5
  Customer->>Reader: "Nhớ để ít cơm nhé"
  Reader->>API: op: note, message
  API->>DB: note on the open order, total still 5
  API-->>Reader: 201
```

- **M8.** The Order API (`POST /functions/v1/orders`) accepts a new op, **`note`**, with a `message`, a `delivery_date` and the customer (`customer_id` or `customer_name`). It has no `quantity`.
- **M9.** When the customer has an open order that day, the API saves the note on it and returns `201`. The total doesn't change.
- **M10.** The Zalo reader sends `op: note` when a customer who already has an open order that day sends a message that doesn't change the number of portions. (The reader is a separate system, so this part is built there.)

In both flows, every open tab shows the new note within about 2 seconds.

## 4. Edge cases and errors

### Flow 1: the chef records a note
- **E1. Delivered order:** delivered rows can't be swiped (v4), so they get no note.
- **E2. Cancelled order (0 portions):** the chef can add a note, and the order stays cancelled.
- **E3. Swipe left while recording:** the app stops listening and keeps the note it had before (or none).
- **E4. Nothing heard, or speech error:** the app keeps the note it had before and shows *Không nghe rõ, nói lại* (Couldn't hear clearly, record again).
- **E5. Note too long (over 500 characters):** **Lưu** is off and the app shows *Ghi chú dài quá, nói lại* (The note is too long, record it again).
- **E6. No note yet, or still listening:** **Lưu** is off.
- **E7. Microphone blocked, or the browser can't recognise speech:** **🎤 Ghi chú** is off. Sửa, Huỷ and Xoá still work.
- **E8. No internet:** the swipe buttons are off (v4).
- **E9. Lưu tapped twice, or the request is sent again:** only one note is saved. Each save has its own ID, and a repeat with the same ID saves nothing new.
- **E10. The order is delivered or deleted while the sheet is open:** nothing is saved, and the app shows ⚠ *Đơn đã giao hoặc đã xoá*.
- **E11. Saving fails for another reason:** the sheet stays open with the note, and the app shows the error.

### Flow 2: the customer sends another Zalo message
- **E12. No open order that day (none, or only a delivered one):** nothing is saved, and the API returns `409 no_open_order`. A note never creates an order. The reader then handles the message as it does today.
- **E13. Cancelled order (0 portions):** the note is saved, and the order stays cancelled.
- **E14. The same message sent again:** the API returns `200` and saves nothing new. The same message key with different text returns `409 idempotency_conflict`.
- **E15. Bad request (a quantity is sent, or the message is empty or over 2000 characters):** the API returns `422` and saves nothing.

## 5. Server changes
- **D1.** `order_lines.op` allows a new value, `note`. A note line has `quantity = 0` and `requested_quantity = null`. Lines still can't be changed after they're saved (v2).
- **D2.** `place_order_line` accepts op `note`. It needs a message and no quantity. With no open order it returns `no_open_order`. Both flows use this one function.
- **D3.** `apply_order_command` gets a new last parameter, `p_note` (default null), so existing callers keep working. Op `note` needs a 1–500 character note and no quantity. Other ops must not have a note. A note saved by the chef has `source = 'staff'` and `created_by` = the chef. It doesn't go through the Assistant.
- **D4.** The Order API (`validate.ts`) accepts op `note`, following M8 and E15.
- **D5.** The row shows a note line as `📝 ít cơm` with its time, and no number.
- **D6.** One forward-only migration: `20261202000000_order_notes.sql`.

## 6. Scenarios (Given/When/Then)
**Main flows**
- **S1. The chef records a note.** Given Lê Hương's order is 7, when the chef swipes the row, taps 🎤 Ghi chú, says *ít cơm không hành* and taps Lưu, then a note line is saved, the total is still 7, and the row shows *📝 ít cơm không hành*.
- **S2. The chef records again.** Given the sheet shows *ít cơm mạnh* (misheard), when the chef taps Nói lại and says *ít cơm không hành*, then only *ít cơm không hành* is shown and saved.
- **S3. A Zalo follow-up.** Given Lan pre-ordered 5 for tomorrow, when the reader sends `op: note` with *Nhớ để ít cơm nhé*, then `201`, a note line is saved, and the total is still 5.

**Edge cases and errors**
- **S4. Swipe left while recording.** Given the sheet shows *ít cơm*, when the chef records and swipes left, then the sheet still shows *ít cơm*. (E3)
- **S5. A cancelled order.** Given an order with 0 portions, when a note is added by either flow, then it is saved and the order stays cancelled. (E2, E13)
- **S6. Microphone blocked.** Then 🎤 Ghi chú is off, and Sửa, Huỷ and Xoá still work. (E7)
- **S7. Delivered while the sheet is open.** When the chef taps Lưu, then nothing is saved and ⚠ is shown. (E10)
- **S8. No pre-order on Zalo.** Given Lan has no open order that day, or only a delivered one, when the reader sends a note, then `409 no_open_order` and nothing is saved. (E12)
- **S9. Sent twice.** When the same note is sent again, by Lưu or by the reader, then there is still one note line. (E9, E14)
- **S10. Bad request.** When op `note` comes with a quantity or an empty message, then it is refused and nothing is saved. (E15, D3)
- **S11. Counts.** Given an order of 5 with a note, then the order and portion counts are the same as without the note.
- **S12. Not signed in.** Then `apply_order_command` is refused, and the Order API still needs its API key (no change).

## 7. Plan
| Step | What | Done when |
|---|---|---|
| 1. Server | §5 D1–D4 and D6. pgTAP tests in `supabase/tests/order_notes.sql`, Deno tests for the API. | S3, S5 and S7–S12 pass. The older tests still pass. |
| 2. Web | The 🎤 Ghi chú button and `NoteSheet.vue` (reusing `web/src/lib/speech.ts`), the 📝 line, and the result bar. Demo mode too. Vitest for the sheet states (M3–M5, E3–E6). | S1, S2, S4–S7 and S11 pass in the browser against a local stack. |
| 3. Zalo reader (separate system) | Send `op: note` (M10). | S3 works with a real Zalo message. |

Release step 1 first (`supabase db push`, then deploy the `orders` function). It only adds things, so nothing that runs today breaks. Then merge step 2. Step 3 can come any time after step 1.

CI can't speak, so real speech is checked by hand on a phone (S1, S2, S4).

## 8. Not in scope
- Typing or editing the note's text. If the app mishears, the chef taps Nói lại.
- Changing or deleting a saved note. To correct one, add a new note.
- Saying a note to the Assistant in the main talk bar, or adding one from the walk-in form (v3.2).
- Changing the number of portions and adding a note in one step. Use Sửa, then 🎤 Ghi chú.

## 9. Results
**Steps 1 and 2 (2026-12-01), local stack.** Step 3 (Zalo reader) is not done: it is built in that system.
- Tests: pgTAP 157/157 (`supabase/tests/order_notes.sql`, 31 new), Deno 33/33, web Vitest 124/124 (`web/src/lib/noteSheet.test.ts`), type check and build (46.4 KB gzipped).
- Browser (Playwright, Chromium 390×844, vi-VN) against the local stack, 41 checks: the Order API cases of Flow 2, then S1, S2, S4–S7 and S11 with a **fake speech recogniser**. Demo mode saves a note too.
- Choices this spec didn't settle:
  - **Nói lại** starts recording at once, hands-free; the big button then reads *Chạm khi nói xong* (Tap when done).
  - A recording stops by itself after 60 s (the talk bar's 15 s would be too short for a note, and would make E5 unreachable).
  - The **🎤 Ghi chú** button doesn't depend on `VITE_VOICE`, because notes don't use the Assistant.
- The sheet's states are in `web/src/lib/noteSheet.ts`.
- Not verified: real speech and touch on a phone (S1, S2, S4), Chrome Android and iOS Safari.

# Voice commands — spec v3.2
[spec v1](spec.md), [spec v2](spec.v2.md), [spec v3](spec.v3.md) and [spec v4](spec.v4.md) still hold unless this document replaces them.

## 1. Problems
Recording an order by voice is very powerful, however sometimes the AI assistant doesn't work because of
- The assistant is offline
- The assistant might be too busy with other text processing

## 2. Goal
The chef can add a new order without depending on AI assistant.

## 3. Flow Design

Use the same "Hold to talk" button, the chef holds the button to say a customer name, then if they swipe right we show a form for the customer name and input for chef to specify the order number.

## 4. Requirements (EARS)
**The day's orders** are the **open** orders for the date on screen: not delivered and not deleted. Cancelled orders (0 portions) count, because they can be brought back (v4 F7).

A name **matches** an order when it is the same name, ignoring upper/lower case, word order and a title at the start (like "Chị" or "Anh"). These are the v3 E7 rules. Today only the Assistant has them, so the web app needs its own copy, checked with the same test cases, and it runs them on the orders it already has.

### Hold and swipe
- **G1.** While the chef holds the talk button, the app shall show the hint *Thả tay để gửi · Vuốt trái để huỷ · Vuốt phải để nhập số* (Let go to send · Swipe left to cancel · Swipe right to type the number).
- **G2.** When the chef swipes right more than 80 px while holding, the app shall stop listening and use the words shown in the bubble at that moment (temporary words included) as the customer name.
- **G3.** When the chef lets go without swiping, the app shall send the words to the Assistant, as in v3 (no change).
- **G4.** When the chef swipes left more than 80 px while holding, the app shall cancel and send nothing, as in v3 E9 (no change).
- **G5.** If the chef swipes right before any words are shown, then the app shall do nothing and keep listening. Letting go after that follows G3.

### Find the customer
- **N1.** When the name matches none of the day's orders, the app shall open the **new order form** with the name filled in.
- **N2.** When the name matches exactly one order, the app shall ask *Khách "Lê Hương" đã có đơn (7 suất). Đúng khách này?* (Lê Hương already has an order (7 portions). Is this the right customer?) with two buttons: **Đúng** (Yes) and **Nói lại** (Say again). The name shown is the one stored on the order. For a cancelled order, the question shall say *Khách "Lê Hương" đã huỷ đơn. Đúng khách này?* (Lê Hương cancelled their order. Is this the right customer?).
- **N3.** When the chef taps **Đúng**, the app shall open the **edit form** for that order with its current number. Saving shall **change** the number to the new one, like v4 Sửa (`apply_order_command`, op `set`).
- **N4.** When the chef taps **Nói lại**, the app shall close the question and save nothing. The chef holds the talk button again to say the name.
- **N5.** When the name matches two or more orders, the app shall list them. The chef picks one (then N3) or taps **Nói lại** (then N4).

### Form
- **F1.** The form shall show the date on screen, the number of portions with − and + buttons, and the buttons **Lưu** (Save) and **Huỷ** (Cancel).
  - New order form: the name can be edited; the number starts at 1; lowest 1.
  - Edit form: the name is fixed; the number starts at the current total; lowest 0 (0 cancels the order, as in v4).
  - Highest 999 in both, the same as v4.
- **F2.** While the name is empty, the app shall turn off **Lưu**.
- **F3.** When the chef taps **Lưu** in the new order form and the name now matches one of the day's orders, the app shall save nothing and ask the N2 question (or show the N5 list).
- **F4.** When the chef taps **Lưu** in the new order form, the app shall create the order for the date on screen through `add_order` (A2). It does not use the Assistant and does not create a `voice_commands` row.
- **F5.** When saving works, the app shall close the form and show ✓ *Lê Hương = 4 suất* (new order) or ✓ *Lê Hương = 4 suất (từ 7)* (edit) in the result bar within 1 second.
- **F6.** When the chef taps **Huỷ** or taps outside the form, the app shall close it and save nothing.

### When something goes wrong
- **U1.** If the phone has no internet, then the talk button stays off and the app shows the offline banner, as in v3 (no change). Speech recognition needs the internet too.
- **U2.** If **Lưu** is tapped twice, or the app sends the request again, then the app shall save only one order line. Each save carries one ID made by the app, and a repeat with the same ID does nothing new (v4 F4).
- **U3.** If an open order with the same customer key already exists when `add_order` runs (for example, another phone created it a moment ago), then the app shall save nothing and ask the N2 question for that order.
  - Limit: Zalo orders are keyed by the Zalo user ID, not by the name (v2 D1). So if a Zalo order for the same person arrives after the form opened, it is not caught, and the person ends up with two orders. The chef can delete one with v4 Xoá.
- **U4.** If saving fails, then the app shall keep the form open with what the chef entered and show the error.

### Always
- **A1.** Every order line saved from the form shall have `source = 'staff'` and `created_by` = the signed-in chef (v4 F5).
- **A2.** The server shall provide a new staff function, `add_order(p_delivery_date, p_customer_name, p_quantity, p_command_id)` (`POST /rest/v1/rpc/add_order`, staff login, like v4 `apply_order_command`).
  - It only creates: when the customer key `lower(trim(name))` already has an open order that day, it returns `status: 'exists'` with that order and saves nothing (U3).
  - Otherwise it calls `place_order_line` with op `add` and returns `created`. A repeat with the same `p_command_id` returns `replayed`.

### Not in scope
- Opening the form when the microphone is blocked. The app then shows the typed command box (v3), which has no swipe.
- Changing the date from the form, prices, and cancel or delete from the form (use v4 row commands).

### Open question
- **Q1.** Should a name match ignore Vietnamese accents ("Le Huong" = "Lê Hương")? v3 E7 doesn't say. Ignoring them finds more existing orders, but it may ask about the wrong person more often.

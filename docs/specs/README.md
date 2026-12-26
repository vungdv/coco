# Bếp Phương Bắc: the big picture

What the product is for, who uses it, and how its parts fit together. Each part has its own folder here, with its requirements, design and delivery plan. How these docs are written: [WRITING-RULES.md](../WRITING-RULES.md). How the parts are built: [architecture](../architecture/README.md).

## 1. Vision

**For** small kitchens that take pre-orders for lunch in a Zalo group chat, **who** must know each day who ordered how many portions, **the** Bếp Phương Bắc order book **is a** list on each kitchen's phones, kept apart from every other kitchen's, **that** fills itself from the chat and from the chef's voice, and that staff tick off as the food goes out. **Unlike** reading the chat and keeping a paper list, it never loses or doubles an order, and it shows every change a customer made.

## 2. Goals

| # | Outcome for users | Measure |
|---|---|---|
| G1 | Every pre-order written in the Zalo group reaches the day's list without anyone typing it. | Messages understood correctly on the test set: 99 % (101 messages, 2026-11-26). Every message that made no order can be found by the owner. |
| G2 | Staff see what to cook and deliver today at a glance, on a phone in the kitchen. | The list is on screen within 3 s on a slow mobile connection; orders and portions still to deliver are counted for them. |
| G3 | The chef records or fixes an order without typing, with busy hands. | A spoken command shows its result within 10 s (typically 2 to 4 s); a change on a row within 1 s. |
| G4 | No order is lost or doubled, even when something is down. | No duplicate order in any test; while a part is down, orders wait and are saved once it is back. |
| G5 | The customers' chat stays private. | Chat text is understood on the shop's own computer and is never written to a log. |

## 3. Product flow

How an order gets from a customer to the day's list. People are stick figures, the parts built in this repo are blue (the order book, dark blue, is what every path writes to), and grey dashed boxes run outside this repo. The name in italics is the capability, which the story map (§4) links. The Assistant, a program on the shop's computer, is the one helper between the chat or the chef's voice and the order book: it turns each chat message and each spoken command into a change to the order book, and the order book keeps it. The walk-in form and the row commands do not use it.

```mermaid
usecase-beta
direction LR
actor customer("Customer"):::human
actor chef("Chef and staff"):::human

systemBoundary outsideBox["Outside this repo"]:::outsideGroup
  zalo["Zalo group chat"]:::outside
  speech["The phone's speech recognition"]:::outside
end

systemBoundary hereBox["Built in this repo"]:::hereGroup
  intake["`Reads the chat for orders
*preorder*`"]:::here
  voice["`Takes the chef's spoken command
*voice-commands*`"]:::here
  walkin["`Walk-in order form
*walk-in*`"]:::here
  rows["`Change, cancel, delete or note one row
*row-commands*`"]:::here
  assistant["`The Order Assistant: turns each Zalo
message and spoken command into an order change
*order-assistant*`"]:::key
  ledger["`The order book: every order and change
*order-ledger*`"]:::key
  board["`The day's list, ticked as food goes out
*order-board*`"]:::here
end

customer -- "pre-order or change" --> zalo
zalo --> intake
customer -- "at the counter" --> chef
chef -- "holds the talk bar" --> speech
speech --> voice
speech -- "swipes right" --> walkin
chef -- "slides a row" --> rows
chef -- "ticks delivered" --> board
intake --> assistant
voice --> assistant
assistant --> ledger
walkin --> ledger
rows --> ledger
board --> ledger
ledger live@-- "shows every change" --> board

classDef human fill:#fff4d6,stroke:#c98a00
classDef here fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
classDef key fill:#2f6fcf,stroke:#163d7a,stroke-width:3px,color:#ffffff
classDef outside fill:#f3f3f3,stroke:#888888,stroke-dasharray:5 5,color:#333333
classDef hereGroup fill:none,stroke:#2f6fcf
classDef outsideGroup fill:none,stroke:#999999,stroke-dasharray:5 5
classDef dotted stroke-dasharray:3 3
class live dotted
```

What staff see of one customer's order for one day. Blue is an order that is still to be cooked, green is delivered, and red is an order that will not be cooked.

```mermaid
stateDiagram-v2
  direction LR
  [*] --> Open: first order line
  Open --> Cancelled: total reaches 0
  Cancelled --> Open: portions added again
  Open --> Delivered: staff tick it
  Delivered --> Open: staff untick it
  Open --> Deleted: chef deletes a mistake
  Cancelled --> Deleted: chef deletes it

  classDef active fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
  classDef done fill:#e3f6e8,stroke:#2e8b57,color:#0f3d22
  classDef stopped fill:#fde8e8,stroke:#c0392b,color:#5c1a12
  class Open active
  class Delivered done
  class Cancelled stopped
  class Deleted stopped
```

A cancelled order stays on the list, muted, so staff know not to cook it. A deleted order leaves the list, but its history is kept. New portions for a customer whose order was delivered start a new order.

## 4. Story map

The activities run left to right in the order a day goes. Under each is the capability that serves it.

| Order by chat | Order at the counter | Fix an order on the list | Serve the day |
|---|---|---|---|
| [preorder](preorder/1.requirements.md): pre-orders, changes and cancellations written in the Zalo group become order lines | [voice-commands](voice-commands/1.requirements.md): the chef says "Lê Hương, 4 suất" and the Assistant does it | [row-commands](row-commands/1.requirements.md): slide a row to change its number, cancel, delete, or record a note by voice | [order-board](order-board/1.requirements.md): the day's orders and counts, ticked delivered, live on every phone |
| | [walk-in](walk-in/1.requirements.md): the chef says a name, swipes right and types the number, without the Assistant | | |
| [order-assistant](order-intake/1.requirements.md), under both ways to order: one Order Assistant takes every Zalo message and every spoken command, keeps it until it has handled it, handles it once, and keeps a record of what made no order | | | |
| [order-ledger](order-ledger/1.requirements.md), under every activity: the order book that keeps each customer's order and every change to it | | | |
| [restaurants](restaurants/1.requirements.md), under every activity: each restaurant sees and changes only its own orders | | | |
| [monitoring](monitoring/1.requirements.md), under every activity: the owner sees that messages become orders, and is told when they stop | | | |

The order book, restaurants and monitoring serve every activity. The order book stays one capability: it has one vocabulary (order, line, open order, total) and one home in the code, and every other capability writes to it through its published contracts.

| Capability | Activity | Status |
|---|---|---|
| [preorder](preorder/1.requirements.md) | Order by chat | Built here, running at the shop. Each message is read with the customer's open orders. Notes sent on Zalo: planned. |
| [order-assistant](order-intake/1.requirements.md) | Order by chat, Order at the counter | Built here, running at the shop: the redesigned Assistant, which reads chat messages better, since 2026-12-23. It saves every chat message, and carries out each spoken command and answers the chef. It stops when something it needs is down, until someone starts it again. These gaps are its next [tasks](order-assistant/3.tasks.md#gaps-since-the-switch). |
| [voice-commands](voice-commands/1.requirements.md) | Order at the counter | Built here (staff app). Shown when the talk bar is switched on. Not yet checked with real speech on a phone. |
| [walk-in](walk-in/1.requirements.md) | Order at the counter | Built here (staff app). Shown with the talk bar. |
| [row-commands](row-commands/1.requirements.md) | Fix an order on the list | Built here (staff app). Live. |
| [order-board](order-board/1.requirements.md) | Serve the day | Built here (staff app). Live at the shop's web address. Ticking offline and installing to the home screen: planned. |
| [order-ledger](order-ledger/1.requirements.md) | All | Built here. Live. A change with no day that goes to the customer's next open order: planned. |
| [restaurants](restaurants/1.requirements.md) | All | Built here. Several restaurants in one system, each seeing and changing only its own orders; the running shop is the first. |
| [monitoring](monitoring/1.requirements.md) | All | Built in part, on the shop's computer: a dashboard shows whether the Message channel, the Assistant and the event queue work, how many orders and notes were saved, how many inputs wait, and which ones failed. The owner is told in a Slack channel when a part stops, when an input fails and when orders wait. Planned: being told that the computer is off, and no alerts while the shop is closed. |
| Zalo group chat | Order by chat | Owned by Zalo. |
| Speech recognition | Order at the counter, notes | Owned by the phone's browser (Google, Apple). |
| Staff accounts | Serve the day | Owned by the sign-in service. The operator, who runs the product, creates each account and makes it a member of one restaurant. |

## 5. Non-goals

- Prices, payments and bills.
- Menus, dishes and stock: an order is a number of portions.
- An app or account for customers.
- Replying to customers in Zalo, or reading more than one group.
- Images, stickers and voice messages sent by customers.
- Delivery addresses, routes and times of day.
- Signing up a restaurant without the operator, one person in several restaurants, and settings per restaurant ([restaurants](restaurants/1.requirements.md) non-goals).

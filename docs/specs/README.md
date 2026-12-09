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

## 3. Actors and channels

| Actor | Role |
|---|---|
| Customer | Orders by writing in the shop's Zalo group ("mai cho chị 2 phần"), or in person at the counter. |
| Chef and staff | Members of one restaurant. Use the staff app on their phones: see the day's orders, tick them delivered, change a row, add a walk-in, or speak a command. |
| Shop owner | Runs their restaurant's Assistant on the shop's computer. |
| Operator | Runs the product: creates each restaurant, its staff accounts, and the key its Assistant uses ([restaurants](restaurants/1.requirements.md)). |
| Zalo Order Assistant (automated, built here) | Reads the group chat, understands each message with a language model on the shop's computer, and records the order. Also carries out the chef's spoken commands. |
| Zalo (outside) | The chat app where customers write. The Assistant only reads it, and never writes. |
| The phone's speech recognition (outside) | Turns the chef's voice into text in the browser. The browser sends the audio to Google or Apple. |

## 4. Product flow

How an order gets from a customer to the day's list. People are yellow, the parts built in this repo are blue (the order book, dark blue, is what every path writes to), and grey dashed boxes run outside this repo.

```mermaid
flowchart LR
  customer(["Customer"])
  chef(["Chef and staff"])

  subgraph outsideBox ["Outside this repo"]
    zalo["Zalo group chat"]
    speech["The phone's<br/>speech recognition"]
  end

  subgraph hereBox ["Built in this repo"]
    intake["Reads the chat,<br/>records each order<br/><small>zalo-intake</small>"]
    voice["Carries out a<br/>spoken command<br/><small>voice-commands</small>"]
    walkin["Walk-in order form<br/><small>walk-in</small>"]
    rows["Change, cancel, delete<br/>or note one row<br/><small>row-commands</small>"]
    ledger["The order book:<br/>every order and change<br/><small>order-ledger</small>"]
    board["The day's list,<br/>ticked as food goes out<br/><small>order-board</small>"]
  end

  customer -->|pre-order or change| zalo
  zalo --> intake
  customer -->|at the counter| chef
  chef -->|holds the talk bar| speech
  speech --> voice
  speech -->|swipes right| walkin
  chef -->|slides a row| rows
  chef -->|ticks delivered| board
  intake --> ledger
  voice --> ledger
  walkin --> ledger
  rows --> ledger
  board --> ledger
  ledger -.->|shows every change| board

  click intake "zalo-intake/1.requirements.md"
  click voice "voice-commands/1.requirements.md"
  click walkin "walk-in/1.requirements.md"
  click rows "row-commands/1.requirements.md"
  click ledger "order-ledger/1.requirements.md"
  click board "order-board/1.requirements.md"

  classDef person fill:#fff4d6,stroke:#c98a00,color:#3d2a00
  classDef here fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
  classDef key fill:#2f6fcf,stroke:#163d7a,stroke-width:3px,color:#ffffff
  classDef neighbour fill:#ffffff,stroke:#2f6fcf,color:#0b2a5c
  classDef outside fill:#f3f3f3,stroke:#888888,stroke-dasharray:5 5,color:#333333
  classDef event fill:#f3e8ff,stroke:#7e57c2,color:#2e1a5c
  classDef hereGroup fill:none,stroke:#2f6fcf
  classDef outsideGroup fill:none,stroke:#999999,stroke-dasharray:5 5
  class customer,chef person
  class intake,voice,walkin,rows,board here
  class ledger key
  class zalo,speech outside
  class hereBox hereGroup
  class outsideBox outsideGroup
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

## 5. Story map

The activities run left to right in the order a day goes. Under each is the capability that serves it.

| Order by chat | Order at the counter | Fix an order on the list | Serve the day |
|---|---|---|---|
| [zalo-intake](zalo-intake/1.requirements.md): pre-orders, changes and cancellations written in the Zalo group become order lines | [voice-commands](voice-commands/1.requirements.md): the chef says "Lê Hương, 4 suất" and the Assistant does it | [row-commands](row-commands/1.requirements.md): slide a row to change its number, cancel, delete, or record a note by voice | [order-board](order-board/1.requirements.md): the day's orders and counts, ticked delivered, live on every phone |
| | [walk-in](walk-in/1.requirements.md): the chef says a name, swipes right and types the number, without the Assistant | | |
| [order-ledger](order-ledger/1.requirements.md), under every activity: the order book that keeps each customer's order and every change to it | | | |
| [restaurants](restaurants/1.requirements.md), under every activity: each restaurant sees and changes only its own orders | | | |

The order book and restaurants serve every activity. The order book stays one capability: it has one vocabulary (order, line, open order, total) and one home in the code, and every other capability writes to it through its published contracts.

| Capability | Activity | Status |
|---|---|---|
| [zalo-intake](zalo-intake/1.requirements.md) | Order by chat | Built here, running at the shop. Notes sent on Zalo: planned. |
| [voice-commands](voice-commands/1.requirements.md) | Order at the counter | Built here (staff app and Assistant). Shown when the talk bar is switched on. Not yet checked with real speech on a phone. |
| [walk-in](walk-in/1.requirements.md) | Order at the counter | Built here (staff app). Shown with the talk bar. |
| [row-commands](row-commands/1.requirements.md) | Fix an order on the list | Built here (staff app). Live. |
| [order-board](order-board/1.requirements.md) | Serve the day | Built here (staff app). Live at the shop's web address. Ticking offline and installing to the home screen: planned. |
| [order-ledger](order-ledger/1.requirements.md) | All | Built here. Live. A change with no day that goes to the customer's next open order: planned. |
| [restaurants](restaurants/1.requirements.md) | All | Built here. Several restaurants in one system, each seeing and changing only its own orders; the running shop is the first. |
| Zalo group chat | Order by chat | Owned by Zalo. |
| Speech recognition | Order at the counter, notes | Owned by the phone's browser (Google, Apple). |
| Staff accounts | Serve the day | Owned by the sign-in service. The operator creates each account and makes it a member of one restaurant. |

## 6. Non-goals

- Prices, payments and bills.
- Menus, dishes and stock: an order is a number of portions.
- An app or account for customers.
- Replying to customers in Zalo, or reading more than one group.
- Images, stickers and voice messages sent by customers.
- Delivery addresses, routes and times of day.
- Signing up a restaurant without the operator, one person in several restaurants, and settings per restaurant ([restaurants](restaurants/1.requirements.md) non-goals).

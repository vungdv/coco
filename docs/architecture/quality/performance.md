# Performance efficiency (ISO/IEC 25010: performance efficiency)

How fast the board and the commands answer, for whoever changes a screen, a query or the Assistant. Each capability's `1.requirements.md` lists the IDs that constrain it; the [25010 walk](README.md#the-25010-walk) shows them all.

Baseline: Google's [Core Web Vitals](https://web.dev/articles/vitals) for the web app.

## Scenarios

| ID | Source | Stimulus | Environment | Response | Response measure | Capabilities | Verified by |
|---|---|---|---|---|---|---|---|
| Q-PERF-1 | Staff | Open the board's address | Mid-range phone, slow 4G, cold cache | The list is shown without layout shift | List visible ≤ 3 s; Largest Contentful Paint (LCP) < 2.5 s, Interaction to Next Paint (INP) < 200 ms, Cumulative Layout Shift (CLS) < 0.1 | order-board | Manual Lighthouse mobile run; not in CI yet (risks TD-6) |
| Q-PERF-2 | A build | Produces the web bundle | CI | Initial JavaScript within budget | ≤ 150 KB gzipped (now 46 KB) | order-board | `npm run size` in CI (fails the build) |
| Q-PERF-3 | Another phone, the Assistant, a staff command | Changes an order of the selected day | Board open, online | The board shows the change without a reload | ≤ 2 s | order-board, order-ledger | Manual two-device check; browser runs against a local stack |
| Q-PERF-4 | Staff | Reopen a day already loaded | Any network | The saved copy is shown, then refreshed | Rows ≤ 500 ms | order-board | Manual |
| Q-PERF-5 | The chef | Lets go of the talk bar | Assistant running, also during a Zalo backfill | The result bar shows the outcome | p95 ≤ 10 s; measured 1.6–4.1 s without backfill; model p95 1.4 s | voice-commands | `reports/voice-accuracy-v3.md`; during backfill not measured (risks R-5) |
| Q-PERF-6 | The chef | Saves a row command, a walk-in or a note | Online | The result bar shows ✓ | ≤ 1 s | row-commands, walk-in | Browser runs against a local stack |
| Q-PERF-7 | The board | Loads a day | 500 orders | Only needed columns are read | Query < 300 ms; 100 orders < 30 KB of payload | order-board, order-ledger | `ORDER_COLUMNS`; manual |

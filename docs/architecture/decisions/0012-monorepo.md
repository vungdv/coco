# ADR-0012: One repository for the whole product

- Status: Accepted
- Date: 2026-12-08

## Context and problem statement

The product lived in two repositories: `coco` (web app and Supabase) and `coco-zalo-qwen` (the Zalo Order Assistant). Every cross-cutting feature (voice commands, notes) needed specs and pull requests in both, with links to local paths on one person's computer, and the two specs drifted.

## Considered options

1. Keep two repositories.
2. One repository with a folder per deployable.

## Decision outcome

Option 2:

```
apps/web/                      staff web app (Vue), deployed to GitHub Pages
apps/zalo-order-assistant/     the Assistant (Python), runs on the shop's computer
supabase/                      database migrations, pgTAP tests, Edge Functions
docs/                          specs per capability, architecture, writing rules
```

`supabase/` stays at the root because the Supabase CLI expects it there (`supabase db push`, `supabase test db`). The Assistant's history was imported with its paths rewritten into `apps/zalo-order-assistant/`, without the `.playwright-cli/` browser snapshots. CI runs each app's checks when its folder changes; the deploy workflow runs only when the web or the migrations change.

### Consequences

- Good: one PR per feature across web, database and Assistant; one spec per capability; CI runs every suite.
- Bad: the Assistant's running copy on the shop's computer must be moved to the new folder once, with its `.env` and `data/` (see the root README).

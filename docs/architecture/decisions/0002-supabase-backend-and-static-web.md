# ADR-0002: Supabase as the backend, a static web app on GitHub Pages

- Status: Accepted
- Date: 2026-11-22 (from spec v1 §2)

## Context and problem statement

A small kitchen needs a mobile web app, a database, sign-in, live updates and an API for other systems, at little cost and with no server to run.

## Considered options

1. Supabase (Postgres, Auth, Row Level Security, Realtime, Edge Functions), with a static Vue app on GitHub Pages.
2. A custom server (for example Node with a hosted Postgres).
3. A spreadsheet or no-code tool.

## Decision outcome

Option 1. The web app is Vue 3 + Vite + TypeScript, built by GitHub Actions and served from GitHub Pages under `/<repo>/` with hash routing. All privileged logic lives in Postgres (RLS, `security definer` functions) or in Edge Functions.

### Consequences

- Good: no server to operate; standard auth (Supabase Auth, JWT); live updates for free; migrations as SQL files.
- Good: GitHub Pages is static, so the build holds no secret but the public anon key (Q-SEC-3).
- Bad: business rules live partly in SQL, tested with pgTAP; Edge Functions are deployed by hand (risks TD-9).
- Bad: vendor features (Realtime, PostgREST) shape the staff app's contracts (ADR-0006).

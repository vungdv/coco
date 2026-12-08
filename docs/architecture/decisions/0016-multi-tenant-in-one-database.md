# ADR-0016: Several restaurants share one Supabase project, separated by `restaurant_id` and Row Level Security

- Status: Proposed
- Date: 2026-12-08

## Context and problem statement

The product serves one shop. We want to serve several restaurants, each seeing and changing only its own records. Staff reads rely on Row Level Security (RLS), but every write goes through `security definer` functions or the service role ([ADR-0005](0005-integrations-write-through-the-order-api.md), [ADR-0006](0006-staff-app-uses-postgrest-and-rpcs.md)), and both bypass RLS.

## Decision drivers

- No restaurant may ever see or change another's data.
- Very small budget and little to operate ([ADR-0002](0002-supabase-backend-and-static-web.md)).
- The running shop keeps working during the change.

## Considered options

1. One Supabase project and web deployment per restaurant.
2. One database schema per restaurant in one project.
3. Shared tables with a `restaurant_id`, enforced by RLS and by the functions that bypass it.

For finding the caller's restaurant under option 3: (a) a claim in the JWT's `app_metadata`; (b) a membership table read on each request.

## Decision outcome

Option 3 with (b).

- Every tenant row carries `restaurant_id`. Uniqueness, idempotency keys and locks are scoped by it.
- A person belongs to at most one restaurant. Membership is the only source of staff access, published to other capabilities as `my_restaurant_id()`.
- An integration's restaurant comes from its API key, never from the request.
- Every function that bypasses RLS filters by the restaurant itself.

Option 1 gives the strongest separation with no code change, but cost, migrations and deployments grow with each restaurant. Option 2 repeats every migration per schema and fits PostgREST and Realtime badly.

### Consequences

- Good: one deployment and one migration history; a new restaurant is data, not infrastructure.
- Good: removing a member takes effect on the next request, which a JWT claim would not until the token expires.
- Good: the HTTP contracts do not change, so the Assistant needs no code change.
- Bad: one missed filter in a `security definer` function leaks data across restaurants. Mitigation: a two-restaurant test of every table, function and key (Q-SEC-8).
- Bad: restaurants share one database's limits and outages.
- Bad: we hold other businesses' customer data, which adds duties under the data protection rules ([risks](../risks.md) R-8).
- Bad: one person cannot work for two restaurants with one account. Supporting it needs a new ADR.

To revisit option 1: a restaurant requires its data to be kept apart by contract or law.

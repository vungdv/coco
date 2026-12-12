# Reliability (ISO/IEC 25010: reliability)

How the product keeps every order, once, whatever is down, for whoever changes a write path or the Assistant. Each capability's `1.requirements.md` lists the IDs that constrain it; the [25010 walk](README.md#the-25010-walk) shows them all.

Baseline: service level indicators (SLIs) and objectives (SLOs) with an error budget ([Google SRE, ch. 4](https://sre.google/sre-book/service-level-objectives/)).

## Service level objectives

| SLI | SLO (rolling 30 days) | Error budget | Measured from |
|---|---|---|---|
| Order API: share of requests answered without a 5xx | 99 % | 1 % | `order_api` log lines (Supabase function logs) |
| Voice Command API: share of requests answered without a 5xx | 99 % | 1 % | `voice_command_api` log lines |
| Zalo intake: share of order messages saved, or recorded in the audit log, within 10 minutes of being written, while the Assistant runs | 99 % | 1 % | audit log and Order API logs |

No alert is wired to these yet (risks TD-5): the owner checks the Assistant's status line, and Supabase's logs on demand.

## Scenarios

| ID | Source | Stimulus | Environment | Response | Response measure | Capabilities | Verified by |
|---|---|---|---|---|---|---|---|
| Q-REL-1 | The shop's computer | The Assistant stops or crashes mid-message | Normal operation | Un-acked messages are read again on restart; acked ones are not | 0 lost, 0 duplicated orders | zalo-intake | `test_e2e.py` (restart mid-run), `test_adapter.py` |
| Q-REL-2 | An integration or the web app | Sends the same write twice (retry, double tap, crash) | Any | The ledger stores one line; the same key with other content is refused | 0 duplicate lines | order-ledger, row-commands, walk-in, voice-commands, zalo-intake, restaurants | pgTAP V5, R10, U2; `test_worker.py` VC-3 |
| Q-REL-3 | The model (or, when hosted, the internet, the quota or the token), the order service or the API key | Becomes unavailable or refused | Assistant running | The Assistant holds the queue, acks nothing, shows the pipeline state, logs it every 60 s, retries without limit, then saves in order | 0 lost; state visible within one retry | zalo-intake, voice-commands | `test_coordinator.py` (AC-7, AC-25), `test_worker.py` (VC-7, VC-9) |
| Q-REL-4 | One message or command | Makes the model time out every time | Assistant running | It is given up after the attempt limit, recorded, and the queue moves on | Queue blocked at most `MAX_ATTEMPTS` backoffs | zalo-intake, voice-commands | `test_coordinator.py` (AC-24), `test_worker.py` (VC-8) |
| Q-REL-5 | The Assistant | Dies after claiming a command | Any | The lease runs out, the command is claimed again and finished once | Chef never left on "processing" for more than the lease plus one run | voice-commands | pgTAP W14; `test_worker.py` |
| Q-REL-6 | A release | Changes the schema | Deploy from `main` | Forward-only migrations run (`supabase db push`) before the new web goes live; every migration is additive, so the old web, the Order API and the Assistant keep working | 0 broken running versions | order-ledger, order-board | `.github/workflows/deploy.yml` (migrate before deploy); pgTAP in CI |

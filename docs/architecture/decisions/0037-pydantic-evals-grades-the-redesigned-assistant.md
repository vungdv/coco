# ADR-0037: Pydantic Evals grades the redesigned assistant

- Status: Accepted
- Date: 2026-12-21

## Context and problem statement

The redesigned assistant (`apps/assistant-v2`) needs evals: test cases with right answers, and graders that say what a new prompt, tool or model gets wrong. The current assistant has two hand-written accuracy checks, one for each kind of input. Each has its own case format, its own measures and its own report, and neither can score a live message. We decide what the new evals are built with.

## Decision drivers

- **The same graders before a release and on live messages**, so that a rule means the same thing in both.
- **Chat stays private**: no message text in another service (Q-SEC-4).
- **Standard tools** (AGENTS.md P1) instead of a runner of our own.
- **Little to run**: one developer, one computer in the shop.

## Considered options

| Option | Deciding reason |
|---|---|
| **1. Pydantic Evals** | **Chosen.** A Python library with no server, from the makers of the agent library we already use. It runs the same graders on cases and on live runs |
| 2. Scripts of our own, as the current assistant has | We would write and maintain the case format, the runner and the live scoring ourselves |
| 3. DeepEval | Its live scoring needs the vendor's platform |
| 4. A platform such as Phoenix or Langfuse | One more service to run, which must hold message text to be useful |

The full comparison is in [Evals for the order assistant](../agent-evals.md#tools-compared).

## Decision outcome

Option 1, `pydantic-evals==2.81.0`.

- **A development dependency for now.** The cases, graders and report are in `apps/assistant-v2/evals`, outside the package that runs. The library becomes a dependency of the package when live messages are scored (step 5 of the [rollout](../agent-evals.md#rollout)).
- **Cases are its YAML dataset files**, and graders are plain Python functions behind one evaluator class.
- **The report is our own.** The library's table shows each case, but not our measures, such as the number of wrong actions.
- **Nothing leaves the computer** in an eval run: the spans that the library reads the tokens from are not exported.

## Consequences

- Good: no server, no account, and no message text in another place.
- Good: cases are plain files and graders are functions, so moving to another tool means writing a new runner only.
- Bad: each release needs exactly the same version of Pydantic AI, so the two are upgraded together, after an eval run. The risk is [R-10](../risks.md).
- Bad: there is no screen for browsing results or labelling messages.

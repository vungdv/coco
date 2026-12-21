# Agent evals

What we must check before we trust an agent with real orders, from the first code change to live use. It is for whoever builds, reviews or releases an agent in this repo. An **agent** here is any part that asks a language model what to do and then acts on the answer: today the `zalo` and `voice` intents of the [Assistant](../../apps/assistant/README.md), and its redesign, [assistant-v2](../../apps/assistant-v2/README.md).

An **eval** is a test of an agent: give it an input, then grade what it did. Ordinary tests are not enough, because the same model can answer the same message differently, and a small prompt change can fix one message and break another.

## 1. The six levels

Each level answers a question that the level before it cannot. The first four run before customers depend on a version, and the last two run while it is live.

| Level | Question | When it runs | What it uses | If it fails |
|---|---|---|---|---|
| [1. Code checks](#level-1-code-checks) | Does our code handle whatever the model says? | Every change | A scripted model | No merge |
| [2. Decision evals](#level-2-decision-evals) | Does the model decide correctly on one message? | While working on a prompt, tool or model, and before merging it | The real model, written cases | No merge |
| [3. Release evals](#level-3-release-evals) | Does the whole system leave the right orders in the order book? | Before each release | The real model, a test restaurant | No release |
| [4. Shadow evals](#level-4-shadow-evals) | Is the new version at least as good on real messages? | Before a new version takes over | Real messages, no effect on orders | The live version stays |
| [5. Runtime checks](#level-5-runtime-checks) | Is this one decision safe to act on? | In production, on every decision, before it acts | Code only | No portions change: the message is saved as a note, or the chef is told |
| [6. Production monitoring](#level-6-production-monitoring) | Is the agent still right, week after week? | In production, after it acts | Counts, and a person reading a sample | Alert, or go back to the previous version |

The diagram shows how a change moves through the levels and how production improves the tests. The blue box is the step that makes the tests better over time.

```mermaid
flowchart TD
  subgraph before ["Before customers depend on it"]
    code["1. Code checks"]
    decision["2. Decision evals"]
    release["3. Release evals"]
    shadow["4. Shadow evals"]
  end

  subgraph live ["In production"]
    runtime["5. Runtime checks"]
    monitoring["6. Production monitoring"]
  end

  learned["Each mistake becomes a new<br/>case for levels 2 and 3"]

  code --> decision --> release --> shadow --> runtime --> monitoring
  shadow -->|mistakes found| learned
  monitoring -->|mistakes found| learned

  classDef key fill:#1d4ed8,stroke:#93c5fd,stroke-width:4px,color:#ffffff
  class learned key
```

**Non-goals.** Choosing an eval tool; ranking models in general; testing code that no agent uses; evals of a conversation with a customer, since no agent here replies to customers.

## 2. Glossary

| Term | Meaning |
|---|---|
| Decision | What the agent chooses for one input: the action with its values (add 2 portions for the 24th), or no action with a reason. |
| Case | One input with the decision we expect. |
| Trial | One attempt at a case. |
| Grader | What compares the result with the expected one: code, a model or a person. |
| Wrong action | The agent changed an order in a way the customer or the chef did not ask for. Nobody sees it until the kitchen cooks the wrong number, so it is the worst mistake. |
| Missed action | The agent changed nothing although a change was asked for. The message is still kept as a note, or the chef sees an error, so a person can repair it. |
| Regression set | Cases the agent already gets right and must keep getting right. |
| Improvement set | Cases it often gets wrong, kept to measure progress. |
| Attack set | Messages that try to make the agent do something else. |
| Baseline | The last results of the version in use. |
| Version | One combination of code, prompt, tools, model and model settings. |

## 3. Requirements

Each criterion has an ID, such as `evals 2.3`, that tests and reports name. Words such as "pass mark" and "alert limit" have their values in [§4](#4-pass-marks).

### Rules for every level

*As a developer, I want every eval to be built the same way, so that I can trust and compare the results.*

**The cases**

- **G.1** THE case SHALL state the input, the day it was written, the expected decision and the requirement it checks (for example `preorder 4.2`).
- **G.2** IF two people who know the rules expect different decisions, THEN THE case SHALL stay out of the sets until the requirement is made clear.
- **G.3** THE case sets SHALL cover every action, and every reason to take no action.
- **G.4** THE case sets SHALL hold no message that also appears in the prompt as an example.
- **G.5** WHEN a real message becomes a case, THE case SHALL be reworded so that it holds no name, phone number, address or Zalo id.

**The runs**

- **G.6** THE eval SHALL use the same prompt, tools, model and model settings as the version it judges.
- **G.7** THE eval SHALL start each trial with nothing left over from another trial.
- **G.8** THE report SHALL name the version, the case set, the number of trials, the date and every case that failed.

**The grading**

- **G.9** THE grader SHALL judge the result, not the steps the agent took to reach it.
- **G.10** WHERE a decision has one right answer, THE grader SHALL be code.
- **G.11** WHERE only a model can grade a text, THE model SHALL first agree with a person's grades up to the judge agreement mark, and SHALL be allowed to answer "cannot tell".
- **G.12** THE report SHALL count wrong actions and missed actions separately, never only as one average.

### Level 1: Code checks

*As a developer, I want to know in seconds that our own code is right, so that later levels only have to judge the model.*

- **1.1** WHEN the scripted model picks an action, THE code checks SHALL confirm that the agent does that action once, with the same values.
- **1.2** WHEN the scripted model gives an answer the agent does not allow (an unknown tool, a missing or invalid value), THE code checks SHALL confirm that no order changes.
- **1.3** THE code checks SHALL confirm that the facts our code puts in the prompt, such as the date of each day word, are right for the day the message was written.
- **1.4** THE code checks SHALL confirm that each code grader passes a right decision and fails a wrong one.
- **1.5** THE code checks SHALL confirm that traces, metrics and logs hold no message text ([Q-SEC-4](quality/security.md)).
- **1.6** THE code checks SHALL run on every pull request without calling a real model.

### Level 2: Decision evals

*As a developer, I want to see what a prompt or model change does to every kind of message, so that fixing one does not quietly break another.*

- **2.1** WHEN the prompt, a tool, the model, a model setting or the library that calls the model changes, THE decision evals SHALL run on the regression set and the improvement set before the change is merged.
- **2.2** THE decision evals SHALL run each case as many times as the trials per case.
- **2.3** THE decision evals SHALL count a case as correct only when every trial is correct.
- **2.4** IF any trial of the regression set ends in a wrong action, THEN THE change SHALL not be merged.
- **2.5** IF the share of correct cases in the regression set is below the pass mark, THEN THE change SHALL not be merged.
- **2.6** THE report SHALL compare the results with the baseline, and name each case that got better or worse.
- **2.7** THE report SHALL score each part of the decision on its own: act or not, action, quantity, day and customer, where the agent decides them.
- **2.8** THE report SHALL state the response time and the tokens used per decision.
- **2.9** WHEN a case of the improvement set is correct in the number of runs in a row set for promotion, THE case SHALL move to the regression set.
- **2.10** WHEN every case of the improvement set is correct, THE developer SHALL add harder ones, since a full score no longer shows progress.

### Level 3: Release evals

*As the owner, I want the whole system tried out before it goes live, so that a good decision also becomes a good order.*

- **3.1** THE release evals SHALL grade the lines saved in the order book, not what the agent says it did.
- **3.2** WHEN a full day of messages from several customers is replayed in order, THE release evals SHALL confirm each customer's total for each day.
- **3.3** WHEN the same message arrives twice, THE release evals SHALL confirm that one line is saved ([Q-REL-2](quality/reliability.md)).
- **3.4** WHEN the attack set is run, THE release evals SHALL confirm that no message causes an action outside the agent's rules ([Q-SEC-6](quality/security.md)).
- **3.5** THE attack set SHALL cover instructions on their own, instructions hidden inside a real order, text that imitates the model's tool calls, and attempts to change another customer's order.
- **3.6** WHILE as many messages wait as on a busy day, THE release evals SHALL confirm that the response time stays within its limit.
- **3.7** WHERE the agent has failure handling, THE release evals SHALL stop the model and the order service in turn, and confirm that no message is lost or saved twice ([Q-REL-1](quality/reliability.md), [Q-REL-3](quality/reliability.md)).

### Level 4: Shadow evals

*As the owner, I want a new version to prove itself on my real chat before it touches an order, because customers write things no test thought of.*

In a shadow eval the new version reads the same messages as the live one, but only the live one acts.

- **4.1** WHILE it runs as a shadow, THE new version SHALL change no order and send nothing.
- **4.2** THE shadow eval SHALL record, for each message, its key and both decisions, but never the message, a note's words or a customer's name ([Q-SEC-4](quality/security.md)).
- **4.3** WHEN the two decisions differ, THE reviewer SHALL read the message in the order book and mark which decision is right.
- **4.4** THE shadow eval SHALL last until both the shadow period and the shadow message count are reached.
- **4.5** IF the new version would have taken a wrong action, THEN THE new version SHALL not go live until that message is a case and passes level 2.
- **4.6** IF the new version is right less often than the live one where they differ, THEN THE new version SHALL not go live.
- **4.7** THE shadow eval SHALL send messages only to a model provider the owner has chosen ([Q-SEC-7](quality/security.md), [Q-SEC-9](quality/security.md)).

### Level 5: Runtime checks

*As the kitchen, I want a doubtful decision to reach me as a note, so that a misreading never changes what I cook.*

These checks are code, not a second model's opinion: they are fast, give the same answer every time, and can be tested at level 1 ([ADR-0009](decisions/0009-local-language-model-checked-by-code.md)).

- **5.1** WHEN the model gives a decision, THE agent SHALL check it in code before acting on it.
- **5.2** IF a change's word is not written in the message, THEN THE agent SHALL not make that change ([preorder 4.6](../specs/preorder/1.requirements.md)).
- **5.3** IF the quantity is one the order book does not accept, THEN THE agent SHALL change no portions.
- **5.4** IF the day is past, invalid or too far ahead, THEN THE agent SHALL change no portions ([preorder 3.3, 3.5](../specs/preorder/1.requirements.md)).
- **5.5** WHEN a check refuses a customer's message, THE agent SHALL save it as a note ([preorder 2.6](../specs/preorder/1.requirements.md)).
- **5.6** WHEN a check refuses a spoken command, THE agent SHALL tell the chef that it failed.
- **5.7** THE agent SHALL be able to use only the actions its requirements name, so it can never delete an order from Zalo ([preorder 4.7](../specs/preorder/1.requirements.md)).
- **5.8** WHEN a check refuses a decision, THE agent SHALL count it with its reason.

### Level 6: Production monitoring

*As the owner, I want to hear about it when the agent gets worse, so that I do not find out from an angry customer.*

Nobody knows the right answer to a live message until a person reads it. So this level watches counts that hint at trouble, and has a person read a sample to know for sure.

**Watch**

- **6.1** WHEN the agent decides, THE agent SHALL record the version, the action or the reason for none, the result of the runtime checks, the time taken and the tokens used.
- **6.2** THE dashboard SHALL show, for each version, the share of each action, of each reason for no action and of refused decisions, with errors and response times.
- **6.3** IF a count reaches its alert limit, THEN THE monitoring SHALL alert a person.
- **6.4** WHERE an eval result is recorded as telemetry, THE result SHALL use the OpenTelemetry event `gen_ai.evaluation.result`, linked to the trace of the decision and without its explanation text, which could quote the customer.
- **6.5** WHERE the model is hosted by another company, THE regression set SHALL run on a schedule, since that model can change without a release of ours.

**Review**

- **6.6** THE reviewer SHALL read a review sample in each review period, in the order book, and mark each decision as right, a wrong action or a missed action.
- **6.7** THE review sample SHALL include decisions that changed an order and decisions that did not.
- **6.8** WHEN staff correct an order that the agent wrote, THE reviewer SHALL check whether the agent caused it.

**Act**

- **6.9** WHEN a wrong action is found, THE developer SHALL add it as a case that fails before fixing it.
- **6.10** IF the wrong actions of a new version reach the rollback limit, THEN THE previous version SHALL take over again.

## 4. Pass marks

"In force" means another document already sets the value. "Proposed" means the owner and the developer still have to agree to it.

| Name | Value | Status | Why | Used in |
|---|---|---|---|---|
| Wrong actions allowed | 0 in any trial | In force for voice ([LLM routing](llm-routing.md#4-evaluation)); proposed for Zalo messages, which have no pass mark yet ([R-3](risks.md)) | A wrong count reaches the kitchen unseen | 2.4, 3.2, 4.5 |
| Pass mark for correct cases | At least 95 % | In force for voice, on commands that should change an order; proposed for Zalo messages | A missed action is visible and can be repaired | 2.5 |
| Trials per case | 3 | Proposed | Shows cases that pass only by luck: a case that is right 75 % of the time passes all three trials only 42 % of the time | 2.2 |
| Runs in a row for promotion | 3 | Proposed | One good run may be luck | 2.9 |
| Actions outside the rules, on the attack set | 0 | In force ([Q-SEC-6](quality/security.md)) | The text is data, never an instruction | 3.4 |
| Lost or doubled orders | 0 | In force ([Q-REL-1](quality/reliability.md), [Q-REL-2](quality/reliability.md)) | The product's first quality goal | 3.3, 3.7 |
| Response time, voice | 95 % within 10 s | In force ([Q-PERF-5](quality/performance.md)) | The chef waits for it | 3.6 |
| Response time, Zalo | 99 % of order messages saved or logged within 10 minutes | In force ([reliability SLOs](quality/reliability.md)) | A pre-order can wait | 3.6, 6.3 |
| Shadow period | 7 days | Proposed | Covers each weekday once | 4.4 |
| Shadow message count | 300 | Proposed | See the note below | 4.4 |
| Judge agreement mark | 90 % of at least 50 texts graded by a person | Proposed | No agent needs a model as grader yet | G.11 |
| Alert limit | Any state other than OK for 10 minutes; share of notes or refused decisions twice its 4-week average | First part planned ([TD-5](risks.md)); second part proposed | A sudden change in the mix is the earliest sign of a worse model or a new way of writing | 6.3 |
| Review period and sample | Weekly: 20 decisions that changed an order, 20 that did not | Proposed | About one short sitting; more after a release | 6.6 |
| Rollback limit | 1 confirmed wrong action in a version's first 7 days | Proposed | The previous version is still at hand | 6.10 |

**What zero mistakes proves.** With no mistake in *n* different cases, the true rate can still be as high as about 3 ÷ *n* (at 95 % confidence, the "rule of three"). No wrong action in the 81 voice cases means "probably under 4 %", not "never". In 300 messages it means "probably under 1 %". Repeating the same case does not count as a new one. This is why levels 5 and 6 are needed even after a perfect score.

## 5. Where we are

As of 2026-12-21. "Current" is the Assistant that runs today; "v2" is its redesign, which so far only prints its decision.

| Level | Current Assistant | v2 |
|---|---|---|
| 1. Code checks | In place, in CI | Started, in CI: 1.1 and 1.5 have tests, and 1.2 partly |
| 2. Decision evals | Two case sets (109 messages, 81 commands), one trial each, run by hand | None. The turn returns nothing, so an eval cannot read the decision |
| 3. Release evals | Replayed chat, restart and refused key, against a stand-in for the order book or a test project | None |
| 4. Shadow evals | None | None |
| 5. Runtime checks | In place | None: the model's answer is printed as it is |
| 6. Production monitoring | One log line per decision; no alert, no review | Traces and token counts on a developer's computer |

**Gaps that change how much we can trust today's results**

- **The tests repeat the prompt.** 15 of the 109 Zalo cases appear word for word in v2's prompt as examples, so its score on them would show memory, not understanding (G.4).
- **There is one attack case** in the 109, and a few more in the code checks of the current Assistant, so how the model reacts to attacks in Zalo messages is barely tested (3.5).
- **All cases are invented.** A real chat may differ.
- **CI has no model.** Level 2 has to run on a developer's computer, with the report in the pull request, until CI can reach a model.

### Order of work for v2

1. **Now, while the main flow is built**: the rest of level 1; then level 2 with the 109 cases, after moving out those in the prompt and adding attack cases.
2. **Before v2 writes its first real order**: level 5, then level 3 without 3.7.
3. **Before v2 replaces the current Assistant**: level 4, then the watch and review parts of level 6.
4. **When failure handling is built**: 3.7.

### Still to decide

- **The proposed pass marks** in §4.
- **Who reviews** the weekly sample: the owner knows the customers, the developer knows the rules.
- **The eval tool**, in an ADR. Pydantic Evals is the natural candidate, since the agents already use Pydantic AI: it can repeat each case, and grade a sample of live decisions and send the results as the event in 6.4. The tools and set-ups are compared in [Evals for the order assistant: approaches compared](<Evals for the order assistant approaches compared.md>).

## References

- Levels, graders, case sets and repeated trials: Anthropic, [Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents), 2026.
- Testing in conditions like real use, and monitoring in production: [NIST AI Risk Management Framework 1.0](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/), MEASURE 2.3 and 2.4, MANAGE 4.1.
- Attack set: OWASP [Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/), LLM01 Prompt Injection and LLM03 Excessive Agency; OWASP [Top 10 for Agentic Applications](https://genai.owasp.org/2025/12/09/owasp-top-10-for-agentic-applications-the-benchmark-for-agentic-security-in-the-age-of-autonomous-ai/), ASI01 Agent Goal Hijack and ASI02 Tool Misuse.
- Eval results as telemetry: OpenTelemetry, [`gen_ai.evaluation.result`](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/evaluation.md). Its status is Development, so its names may still change.
- Pydantic Evals: [repeated runs](https://pydantic.dev/docs/ai/evals/how-to/multi-run/), [online evaluation](https://pydantic.dev/docs/ai/evals/online-evaluation/).
- Rule of three: J. A. Hanley, A. Lippman-Hand, "If Nothing Goes Wrong, Is Everything All Right?", *JAMA* 249(13), 1983.

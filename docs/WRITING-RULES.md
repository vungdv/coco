# Spec Writing Rules

How we write, organise and change specs. It is for anyone who writes or reviews a spec, person or agent; the specsmd agent loads these rules in every phase. Every doc is written in plain language (§9).

## 1. Purpose

A spec answers three questions for anyone who joins later:

1. **Intent**: why the capability exists, and for whom.
2. **Context**: the constraints, sources and decisions it was built under.
3. **Plan**: how it is designed and delivered.

Specs are **living documentation** (docs-as-code): they describe the system as it runs today and change in the same PR as the code. History lives in architecture decision records (ADRs) and git.

We manage two kinds of requirement differently:

- **Functional**: what an end user can see and do. These belong to one capability.
- **Quality**: security, reliability, performance, observability and so on. These cut across capabilities and often appear only as the product grows.

## 2. Structure: big picture and decomposition

```
docs/
  specs/                   product view: one folder per capability, nothing else
    README.md              big picture: vision, goals, actors, flow, story map
    <capability>/          one bounded context
      1.requirements.md    intent, context, glossary, stories, criteria
      2.design.md          structure, contracts, tuning values, tests
      3.tasks.md           delivery plan in vertical slices
  architecture/            architecture view, in arc42 order (ISO/IEC/IEEE 42010)
    README.md              arc42 §1–12: constraints, context, building blocks → 2.design.md
    quality/               §10 cross-cutting requirements, by ISO/IEC 25010
    risks.md               §11 risks and technical debt
    decisions/             §9 ADRs
  WRITING-RULES.md         how both views are written and changed (this file)
```

- **Two views**: `docs/specs/` is the product view, for whoever builds a capability. `docs/architecture/` is the architecture view, for whoever looks across capabilities. Requirements and the architecture description are kept apart (ISO/IEC/IEEE 29148 and 42010); only capability folders go under `docs/specs/`.
- **Map** (`docs/specs/README.md`): the one-page big picture of the product, written as §2.1 says. Its centre is a user story map (Jeff Patton).
- **Capability**: one domain-driven design (DDD) bounded context with one ubiquitous language (its Glossary), matching a module boundary in the code.
- **Split** a capability when it serves more than one map activity or needs two glossaries. Split along design seams; moved requirements are renumbered in their new capability as §6 says.
- **Requirement**: a user story with acceptance criteria. The story meets INVEST: independent, negotiable, valuable, estimable, small and testable. Split a story that is too big to deliver in one vertical slice.

### 2.1 The big picture (`docs/specs/README.md`)

A newcomer reads it to learn why the product exists and how its parts fit together. It describes the **whole product**, not only this repo.

**Sections, in this order:**

| # | Section | Answers | Form |
|---|---|---|---|
| 1 | Vision | Who it is for, what problem it solves, and why this approach | One sentence in Moore's template: *For* … *who* … *the* … *is a* … *that* … *Unlike* … |
| 2 | Goals | What success looks like for users | 3–5 outcomes, each with a measure where one exists |
| 3 | Actors and channels | Who and what takes part | People and outside systems, such as a messaging app or an AI assistant, with one line on each one's role |
| 4 | Product flow | How work moves from start to finish | A diagram or short text, as the diagram rule below says |
| 5 | Story map | Which capabilities serve which activity | Activities across, capabilities under them, then a status table |
| 6 | Non-goals | What the product deliberately does not do | A list |

- **Users' words only**: write it so the owner would understand it and care about it (§9). Frameworks, protocols, backends and technology ADRs belong in the architecture view.
- **The whole product, with its owners marked**: the flow and the story map cover every step users go through, including steps that other systems handle. Each capability's status says who delivers it:
  - *built here*, with its build state;
  - *owned by <system>*, linking to that system's spec where one exists;
  - *planned*.
- **Diagram rule**: plain text is enough for one actor and one channel. Draw the product flow when it involves more than one actor or channel, or any automated actor (an AI assistant, an integration). Draw it as §8 says, and also:
  - Use a `usecase-beta` for who uses the product and what for, and for the product flow, and a `stateDiagram-v2` for a lifecycle that users can see (such as an order's states).
  - In the product flow, name the capability in every box that this repo builds; the story map links them.
  - Show what users experience. Containers and protocols belong in the C4 diagrams of the architecture view (§5).

## 3. Writing functional requirements

- **Introduction**: the problem, the users, the source of truth, constraints and **non-goals**.
- **Criteria**: write them in EARS form, the Easy Approach to Requirements Syntax (WHEN / WHILE / IF … THE … SHALL). Each criterion must meet the ISO/IEC/IEEE 29148 qualities: necessary, unambiguous, singular, feasible, verifiable.
- **IDs**: every requirement and criterion gets a stable ID scoped to its capability (`orders 1.2`). Never renumber, and never reuse a retired ID. Tests name the IDs they verify (BDD Given/When/Then).
- **The tweak test** (what goes where): keep a value in `1.requirements.md` only if a user or the owner would notice or object if it changed a little. If a standard already defines the value, name the standard. Everything else goes to `2.design.md` (Tuning Values, Contracts): thresholds, timings, retries, API and event names, error codes, markup, storage formats. Replace the value with a Glossary term that says what it is for, so the criterion stays testable.

## 4. Quality requirements

Quality requirements are usually **architecturally significant**: they shape the structure, and they cost the most when found late. Requirements and architecture grow together (the Twin Peaks model), so expect to find new ones.

- **Catalogue**: `docs/architecture/quality/` has one file per ISO/IEC 25010:2023 characteristic that applies, such as `security.md`, `reliability.md`, `performance.md` and `interaction.md`. Observability goes in `maintainability.md`.
- **Form**: write each one as a quality attribute scenario (SEI): source, stimulus, environment, response, **response measure**. Give it an ID (`Q-SEC-3`).
- **Baselines**: cite a standard instead of rewriting it:
  - Security: OWASP ASVS (state the level) and a STRIDE threat model.
  - Reliability and performance: service level indicators and objectives (SLIs and SLOs) with an error budget (Google SRE).
  - Observability: OpenTelemetry and W3C Trace Context.
  - Accessibility: WCAG 2.2 AA.
  - Privacy: the data protection law that applies.
- **Link**: each capability's `1.requirements.md` lists the quality IDs that constrain it. Each quality requirement lists the capabilities it affects.
- **Verify**: back every quality requirement with an automated check where we can (a fitness function: test, budget, lint or alert). Otherwise name the review that checks it.

### Finding the hidden ones

- **When a capability starts**: walk the 25010 characteristics. For each one, link an existing requirement, add a new one, or write "not applicable" with a reason.
- **When the context changes**: re-walk the list. Triggers include a milestone, an incident or postmortem, a new integration or data type, more users or more data, and a new regulation.
- **When we find a gap**: add it to `docs/architecture/quality/`, record it as a risk or technical debt in `docs/architecture/risks.md` (arc42 §11) until met, and raise an ADR if it changes the structure.

## 5. Design, decisions and plan

- **`2.design.md`**: use only the C4 levels you need (context, container, component). Add contracts (OpenAPI, CloudEvents, RFC 9457 errors), data models, Tuning Values (name, value, criteria, why, code constant), error handling and testing strategy. Use arc42 as a checklist, not a template.
- **Decisions**: write one ADR (MADR format) in `docs/architecture/decisions/` for each trade-off, restructure or architecturally significant choice. ADRs are immutable: supersede an ADR instead of editing it. The one edit allowed is the Status line, to say which ADR supersedes it (MADR).
- **`3.tasks.md`**: vertical slices within one bounded context (AGENTS.md P2). Each task names the requirement IDs it delivers.

## 6. Changing the system

- **Delta first**: write a change as ADDED / MODIFIED / REMOVED / RENAMED requirements against the specs it affects (the OpenSpec style). Merge the delta into the specs in the same PR as the code, so `main` always describes the running system.
- **Impact analysis**: before a change, trace the affected IDs through design, code and tests.
- **Restructuring**: when a change crosses capabilities or moves a boundary, write the ADR first, then one delta per capability. Update the map. A requirement moved within a capability keeps its ID. One moved to another capability takes the next free number there, since IDs are scoped to their capability. Either way it notes where it came from ("was walk-in 1.1"), and the old ID is retired, not reused.
- **Retiring**: a REMOVED requirement states why in the PR or ADR, and its tests are removed with it.

## 7. Self-check before approval

- [ ] Intent, context and non-goals are clear; the map links the capability.
- [ ] Every criterion is EARS, passes 29148 and the tweak test, and has a stable ID.
- [ ] The 25010 walk is done, and the quality IDs are linked both ways.
- [ ] Every structural change or trade-off has an ADR.
- [ ] The delta is merged, and every changed ID traces to tests.
- [ ] A reviewer who did not write it can find, understand and act on it without asking the author (§9).

## 8. Diagrams

Diagrams are Mermaid in the markdown, so they are diffed and reviewed in the PR like code. Do not use image files. The legends below are the one place the style is defined.

- **One question per diagram**: the sentence before the diagram says what it answers. Use a `usecase-beta` when there is a person in it (§8.1), a `flowchart` when there is none, and a `stateDiagram-v2` for a lifecycle. Any other kind of diagram needs a change to this section first.
- **Colour by role**: give every box and every subgraph one class from the legends below, and copy their `classDef` lines exactly. Use no other colours and no `style` lines. Each fill has its own dark text colour, so the diagram reads in light and dark mode.
- **Legend in the caption**: the sentence before the diagram also names the colours it uses, in words (for example "grey dashed boxes run outside this repo").
- **People look like people**: draw every human actor (customer, chef, staff, owner, operator) with `actor`, which Mermaid shows as a stick figure. Never draw a person as a box. Only people get a figure: the Assistant, Zalo and other systems are boxes, even when they act on their own. Name the figure after a role in the map's actors table, and draw each role once.
- **Shapes**: in a flowchart, a database is a cylinder `[(…)]`, and browser events through `window` are a circle `((…))`. Everything else is a plain box `[…]`.
- **Groups**: use a subgraph (a `systemBoundary` in a use case diagram) for boxes that belong together, such as the steps built in this repo, the systems outside it, or a shared module. Give it class `hereGroup` when it holds boxes built here and `outsideGroup` when it holds boxes outside.
- **Labels**: say what the box is in a few words, then put the capability or code name under it in `<small>`. Break lines at about 25 characters with `<br/>`. Use case diagrams do this differently (§8.1). Write an element name as `&lt;bpb-name&gt;`.
- **Arrows**: a solid arrow is an action, a call or data. A dotted arrow `-.->` is a browser event, or a step back to an earlier box. Label an arrow when the reason for it is not obvious.
- **Links**: a `click` link points to a file that exists, relative to the markdown file.
- **Layout**: look at the rendered diagram before you open the PR, and try the other direction (`LR` or `TD`) when it is hard to follow.

Legend for flowcharts:

```mermaid
flowchart LR
  subgraph hereBox ["Built in this repo<br/><small>hereGroup</small>"]
    here["A part of this capability<br/><small>here</small>"]
    key["The box the diagram<br/>is about<br/><small>key</small>"]
    neighbour["Another capability<br/>or a shared module<br/><small>neighbour</small>"]
    event(("window<br/><small>event</small>"))
  end

  subgraph outsideBox ["Outside this repo<br/><small>outsideGroup</small>"]
    outside["Another system<br/><small>outside</small>"]
    db[("Its database<br/><small>outside</small>")]
  end

  here -->|an action| key
  key --> neighbour
  key -.->|a browser event| event
  neighbour --> outside
  outside --> db

  classDef here fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
  classDef key fill:#2f6fcf,stroke:#163d7a,stroke-width:3px,color:#ffffff
  classDef neighbour fill:#ffffff,stroke:#2f6fcf,color:#0b2a5c
  classDef outside fill:#f3f3f3,stroke:#888888,stroke-dasharray:5 5,color:#333333
  classDef event fill:#f3e8ff,stroke:#7e57c2,color:#2e1a5c
  classDef hereGroup fill:none,stroke:#2f6fcf
  classDef outsideGroup fill:none,stroke:#999999,stroke-dasharray:5 5
  class here here
  class key key
  class neighbour neighbour
  class outside,db outside
  class event event
  class hereBox hereGroup
  class outsideBox outsideGroup
```

Legend for use case diagrams:

```mermaid
usecase-beta
direction LR
actor person("A person"):::human
systemBoundary hereBox["Built in this repo"]:::hereGroup
  goal("Something they do"):::here
  part["`A part
*its code name*`"]:::here
  main["`The box it is about
*its code name*`"]:::key
  other["`Another capability
*its code name*`"]:::neighbour
end
systemBoundary outsideBox["Outside this repo"]:::outsideGroup
  system["Another system"]:::outside
end
person --> goal
person -- "an action" --> part
part --> main
main --> other
other --> system
main live@-- "an event" --> part

classDef human fill:#fff4d6,stroke:#c98a00
classDef here fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
classDef key fill:#2f6fcf,stroke:#163d7a,stroke-width:3px,color:#ffffff
classDef neighbour fill:#ffffff,stroke:#2f6fcf,color:#0b2a5c
classDef outside fill:#f3f3f3,stroke:#888888,stroke-dasharray:5 5,color:#333333
classDef hereGroup fill:none,stroke:#2f6fcf
classDef outsideGroup fill:none,stroke:#999999,stroke-dasharray:5 5
classDef dotted stroke-dasharray:3 3
class live dotted
```

Legend for state diagrams:

```mermaid
stateDiagram-v2
  direction LR
  [*] --> Active
  Active --> Done: finished well
  Active --> Stopped: stopped or cancelled
  Stopped --> Active: started again

  classDef active fill:#e3f0ff,stroke:#2f6fcf,color:#0b2a5c
  classDef done fill:#e3f6e8,stroke:#2e8b57,color:#0f3d22
  classDef stopped fill:#fde8e8,stroke:#c0392b,color:#5c1a12
  class Active active
  class Done done
  class Stopped stopped
```

### 8.1 Diagrams with people

A [use case diagram](https://mermaid.ai/open-source/syntax/usecase.html) (`usecase-beta`) is the only kind we use that has a stick figure, so every diagram with a person in it is one. It comes in two forms:

- **What people do**: ovals `("…")`, each a goal in the person's words, verb first ("Fix an order", not "Call the RPC"). Use it in the map's actors section, and in the introduction of a `1.requirements.md` that serves two or more kinds of people. On the map, each oval is a story map activity, or the job of someone who runs the product; in a capability, it is a user story.
- **How it works**: rectangles `["…"]`, each a step or a part of the system, for the product flow, the context and the components.

In both, people stand outside every `systemBoundary`. The kind is still in beta in Mermaid, so the text or table beside the diagram also says what it shows.

The syntax differs from a flowchart's:

| To draw | Flowchart | Use case diagram |
|---|---|---|
| A person | Not used | `actor chef("Chef"):::human`. The class sets no text colour: the name is drawn on the page, so dark text would vanish in dark mode |
| A group | `subgraph`, may be nested | `systemBoundary`, one level only, with a title short enough for one line |
| A code name under a label | `<br/>` and `<small>` | A Markdown label, with the code name in italics on a second line, as in the legend. HTML tags print as they are, and long lines wrap by themselves |
| A labelled arrow | <code>a --&gt;&#124;label&#124; b</code> | `a -- "label" --> b` |
| A dotted arrow | `a -.-> b` | Give the arrow a name, `a live@--> b`, then `class live dotted` |
| A database | Cylinder `[(…)]` | Rectangle |
| A link | `click` | Cannot: `click` stops the diagram rendering. Link the capability in the text or table beside it |

If two arrow labels touch, shorten one or move its words into the box it points to.

## 9. Plain language

Write every doc in plain language as ISO 24495-1:2023 defines it: the wording, structure and design are so clear that the intended readers can easily find what they need, understand what they find, and use that information. The standard has four principles. Here is what each one means for our docs.

### 9.1 Relevant: readers get what they need

- **Name the readers first**: before you write, say who reads the doc and what they will do with it. The map is for the owner. A capability's spec is for whoever builds or reviews that capability. The architecture view is for whoever works across capabilities. A doc's first lines say what it covers and who it is for.
- **Only what they need**: include what those readers need for that task, and leave out the rest. History goes in ADRs and git (§1). Detail goes in the file that owns it (the tweak test, §3).

### 9.2 Findable: readers can easily find what they need

- **Same order every time**: use the sections and the order this file sets, so every doc of a kind reads the same way.
- **Headings say what is under them**: a reader who scans only the headings knows where to look.
- **Main point first**: in the doc, in each section and in each paragraph.
- **Pick the form that fits**: numbered lists for steps, bullet lists for options, tables for things to compare, and a diagram when it is easier to follow than text (§8).
- **Keep extras out of the way**: put examples, side notes and sources after the main text or in References, not in the middle of a rule.

### 9.3 Understandable: readers can easily understand what they find

- **Familiar words**: use words the readers already know. Use one term for one thing, and the Glossary term where there is one.
- **Explain terms once**: spell out an abbreviation and explain a technical term the first time it appears in a doc, or link to where it is explained. The map uses no technical terms at all (§2.1).
- **Short, direct sentences**: mostly one idea in each. Use the active voice and say who does what: "the kitchen marks the order ready", not "the order is marked ready".
- **Fixed forms stay fixed**: EARS criteria, quality scenarios and ADRs keep their forms. Plain language applies to the words inside them.

### 9.4 Usable: readers can easily use the information

- **Test it with a reader**: in the PR, a reviewer who did not write the doc checks that they can find, understand and act on it without asking the author. For the map, that reader is the owner.
- **Treat confusion as a bug**: when a reader asks a question the doc should have answered, fix the doc.

## References

**Purpose and structure (§1–2)**
- Living documentation: C. Martraire, *Living Documentation*, Addison-Wesley, 2019. Docs-as-code: [Write the Docs](https://www.writethedocs.org/guide/docs-as-code/).
- User story map: J. Patton, *User Story Mapping*, O'Reilly, 2014.
- Vision statement: G. Moore, *Crossing the Chasm*, 3rd ed., HarperBusiness, 2014.
- Diagrams as text: [Mermaid](https://mermaid.js.org/), incl. [use case diagrams](https://mermaid.ai/open-source/syntax/usecase.html).
- Bounded context: E. Evans, *Domain-Driven Design*, Addison-Wesley, 2003; [Fowler, BoundedContext](https://martinfowler.com/bliki/BoundedContext.html).
- INVEST: [B. Wake, 2003](https://xp123.com/articles/invest-in-good-stories-and-smart-tasks/).

**Functional requirements (§3)**
- [ISO/IEC/IEEE 29148:2018](https://www.iso.org/standard/72089.html), Requirements engineering.
- EARS: A. Mavin et al., "Easy Approach to Requirements Syntax", RE'09; [alistairmavin.com/ears](https://alistairmavin.com/ears/).
- Given/When/Then: [Fowler](https://martinfowler.com/bliki/GivenWhenThen.html); [Gherkin reference](https://cucumber.io/docs/gherkin/reference/).

**Quality requirements (§4)**
- [ISO/IEC 25010:2023](https://www.iso.org/standard/78176.html), Product quality model.
- Twin Peaks: B. Nuseibeh, "Weaving Together Requirements and Architectures", *IEEE Computer* 34(3), 2001.
- ASRs: L. Chen, M. A. Babar, B. Nuseibeh, ["Characterizing Architecturally Significant Requirements"](https://eprints.lancs.ac.uk/id/eprint/64499), *IEEE Software* 30(2), 2013.
- Quality attribute scenarios: L. Bass, P. Clements, R. Kazman, *Software Architecture in Practice*, 4th ed., Addison-Wesley, 2021.
- Fitness functions: N. Ford, R. Parsons, P. Kua, *Building Evolutionary Architectures*, 2nd ed., O'Reilly, 2022.
- [OWASP ASVS](https://owasp.org/www-project-application-security-verification-standard/); STRIDE: A. Shostack, *Threat Modeling*, Wiley, 2014.
- SLOs and error budgets: [Google SRE Book, ch. 4](https://sre.google/sre-book/service-level-objectives/).
- [OpenTelemetry](https://opentelemetry.io/docs/specs/otel/); [W3C Trace Context](https://www.w3.org/TR/trace-context/).
- [WCAG 2.2](https://www.w3.org/TR/WCAG22/).

**Design and decisions (§5)**
- [C4 model](https://c4model.com/); [arc42](https://arc42.org/), incl. [§11 Risks and Technical Debt](https://docs.arc42.org/section-11/).
- [OpenAPI](https://spec.openapis.org/oas/latest.html); [CloudEvents](https://cloudevents.io/); [RFC 9457 Problem Details](https://www.rfc-editor.org/rfc/rfc9457).
- [ISO/IEC/IEEE 42010:2022](https://www.iso.org/standard/74393.html), Architecture description.
- ADRs: [M. Nygard, 2011](https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions); [MADR](https://adr.github.io/madr/).

**Changing the system (§6)**
- Delta specs: [OpenSpec](https://github.com/Fission-AI/OpenSpec).
- Project principles: [AGENTS.md](../AGENTS.md).

**Plain language (§9)**
- [ISO 24495-1:2023](https://www.iso.org/standard/78907.html), Plain language — Part 1: Governing principles and guidelines.
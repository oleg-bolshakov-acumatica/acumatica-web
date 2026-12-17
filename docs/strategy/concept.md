# Concept: a general Acumatica toolkit

This document is the single reference for what the project is and is not. When another document, a task, or a scenario seems to contradict it, this document and the [project contract](../../AGENTS.md) win.

## Purpose

**Core statement.** The toolkit lets an agent work in a live Acumatica site the way a careful user works in Modern UI, at the lowest token cost. Every capability is a general mechanism of Acumatica or Modern UI. It is proven on a live site and works on any screen with the same code.

Give an AI agent an efficient, low-cost way to work in a live Acumatica site: read screens, enter data, follow operations, and gather evidence. The first planned use is analysis of support requests in the `claude-acwl` and `codex-acwl` workspaces. The toolkit is an Acumatica-specific service. It is not a Project Accounting, Construction, or billing service, and it is not tied to any other business area.

## Layers

| Layer | Contains | Where it lives | Examples |
| --- | --- | --- | --- |
| 1. MCP server | Invariants and general implementation details of Acumatica and Modern UI. Mechanics: Chrome, CDP, tabs, rendered controls, observation and waiting, result states, safety guards. | `acumatica_proxy/`, `acumatica_contract/`, `acumatica_mcp/` | Resolve a field by technical name inside its view and container. Discover a form's record key. Report a dialog opened by an edit. Refuse a command that operator policy denies. |
| 2. Base skills | How to use layer 1 well on any screen: economical reading, addressing controls, verifying results, handling states, Acumatica concepts that apply everywhere. The feature-enablement screen is the only screen-specific topic. | `skills/acumatica-site/` | Read narrowly. Verify the result, not the dispatch. Stop at an unsupported action. |
| 3. Applied skills | Knowledge of a business area or a task class built on layer 2. | Outside this project for now | Analyze a support request. Prepare and bill a project. |
| Acceptance examples | Scenarios that exercise layers 1 and 2 end to end and reveal gaps. | Tests, fixtures, `scripts/`, `docs/` | Create a project from a template and bill it. |

Layers 1 and 2 know nothing about layer 3 and nothing about specific business forms. A scenario can show that a general concept is missing. Fix it by adding or generalizing the concept, never by adding a scenario-specific command, field name, or screen branch.

## Allowed and not allowed

| Allowed in layers 1 and 2 | Not allowed in layers 1 and 2 |
| --- | --- |
| Modern UI structure: fields, views, containers, grids, lookups, tabs, toolbars, More menus, dialogs, long-running operations | A ScreenID other than the feature-enablement screen, except in tests, fixtures, and documents |
| General Acumatica behavior: record keys and `<NEW>`, dependent fields after an edit, confirmation dialogs, cold loads, role and localization effects | Field names, templates, statuses, or lookups of a particular form |
| Operator settings as data: `record_keys`, `action_policy`, training profiles | Built-in per-screen defaults, command lists per screen, or auto-confirming a known dialog |
| Heuristics that discover facts from the rendered form, with an operator override | Steps of a business process such as billing, releasing, or approving |

## Engineering principles

These principles decide how a capability or a fix is built. They keep the toolkit free of workarounds and parallel reinventions.

1. **Mechanisms, not scenarios.** A capability works on any screen without naming a screen, field, or business step. A scenario that needs a special case reveals a missing general concept (see [Layers](#layers) and decision rule 1).
2. **Proven mechanism first.** Before writing code, reproduce the behavior live and confirm how Modern UI itself does it: its DOM, its application model, its own keys and routes. Record it as a mechanism with evidence. Code and fixtures follow the recorded mechanism. A fixture never defines behavior the live product does not have.
3. **Work with the application, not around it.** Use what Modern UI uses:
   - its view models to read state;
   - its keyboard commands to commit and end edits;
   - its URL routes to open records;
   - its menus to reach commands.

   Product code dispatches no synthetic DOM events, writes no model values, and calls no private application functions that change data.
4. **Read the model, change through the UI.** Reads may use the application state in the page's main world, through one fixed, read-only reader that returns only what a decision needs. Every change is user-level input through Chrome. That way validation, defaulting, permissions, and business logic run exactly as they do for a person.
5. **Signals, not timers.** Wait for an observable change (screen state, model, network, page lifecycle) within a bounded deadline. A fixed sleep, a longer timeout, or a blind retry is not a fix.
6. **Verify the outcome; report what is unknown.** A result states what was observed. Success is never inferred from a sent click or key. When the outcome cannot be verified, the result says `unknown` and carries the evidence.
7. **Safety and policy are invariants.** The following are never weakened to make a step pass:
   - site, context, and record checks;
   - operator policy and read-only mode;
   - no automatic confirmation of dialogs;
   - no input that discards user work, such as Escape in a grid row.
8. **Extend the shared path; do not build a parallel one.** Before adding a tool, argument, result state, or code path, check whether an existing concept generalizes. Each control class has one standard path and one general fallback.
9. **Cost is a design constraint.** Results are compact and use stable references. One read collects what the next decision needs; detail comes on request (decision rule 4). This is the path to the [interaction language over CDP](acumatica-dsl.md).
10. **The right layer.** Mechanics go in the backend, usage guidance in the base skill, and business knowledge in applied skills. A skill instruction does not compensate for a tool defect, and the tool does not encode the agent's judgment.

### Red flags

Stop and look for the missing general concept when a fix:

- names a ScreenID, a field, a status, or a business step in layers 1–2;
- adds a sleep, raises a timeout, or retries without a signal;
- passes only on a fixture, or changes a fixture to behave unlike the live product;
- dispatches synthetic events, evaluates ad-hoc page JavaScript, or writes to the application model;
- loosens a comparison or a guard so a value or a state "fits";
- copies an existing code path instead of extending it;
- adds a skill instruction that works around a tool defect.

### Definition of done for a fix

1. The defect is reproduced live.
2. The mechanism is recorded with evidence.
3. The fix is general and lives at the right layer.
4. The same step is replayed live and passes.
5. A unit or fixture test mirrors the live mechanism.
6. The full test set passes, including the browser tests (`ACUMATICA_TEST_CHROME`).
7. The defect register is updated.

## Decision rules

1. **Is it a mechanism or a scenario?** A mechanism works on any screen with the same code. A scenario names screens, fields, or an order of business steps. Mechanisms belong in layer 1 or 2. Scenarios belong in layer 3 or in acceptance examples.
2. **Policy is data.** Which commands an agent may run, which keys identify a record, and which site and profile may be used are operator settings, not code.
3. **Stop at the boundary, after the fallback.** Every specialized path has a general fallback inside the MCP: `read_visible` and `press_control` act on what is rendered in the active scope, with the same record, policy, and read-only guards. If the fallback cannot verify the target and the result either, the agent reports the gap. It does not look for another browser channel. The gap is recorded in the [backlog](backlog.md) and closed by generalizing a concept.
3a. **A reading is not a conclusion until the page has settled.** Zero rows, an empty field, or an unchanged value right after navigation, an action, or a save can precede the data. Tools report such a state as loading, not as empty. The agent confirms it with `wait_for` or a second read.
4. **Cost matters** (principle 9). A result carries what the next decision needs. Detail is requested through a narrower read, not returned by default. The backend applies `max_bytes` to the serialized structured result and reports when it has truncated the result.
5. **Same contract for both clients.** Codex and Claude Code see identical tools, schemas, and result states.

## Testing the concept

- Run an acceptance example. Every place where it needs a special case exposes a missing general concept or a scenario that leaked into layer 1 or 2.
- A search of the code and base skill for ScreenIDs and form field names returns only the feature-enablement screen.
- Change the scenario, for example to another business area, and the toolkit needs no code change. If it does, treat that as a defect.

## Related documents

- [Project contract](../../AGENTS.md): runtime boundaries, tool table, acceptance steps.
- [Evolution strategy](README.md): what goes to the backend and what goes to the skill.
- [MCP plan](mcp.md) and [skill plan](skills.md): how the layers are built.
- [Backlog](backlog.md): review findings and abstraction candidates still to do.
- [Modern UI control groups](modern-ui-controls.md): standard and fallback paths by control type.
- [Interaction language over CDP](acumatica-dsl.md): direction for a token-efficient, Acumatica-specific automation layer.

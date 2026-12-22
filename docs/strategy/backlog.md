# Backlog: findings and abstraction candidates

Source: a review of the toolkit against the [concept](concept.md), based on a live run on the QA stand on 2026-12-13 (build 27.150.0017.0158). The run created and saved a project from a template and activated it. It stopped at billing because the toolkit has no such command and must not get one. Every item below is a general concept. None depends on a business scenario.

Status values: done (implemented in 0.3.0 or 0.4.0), open, proposed, rejected.

## Findings from the run

| ID | Level | Finding | Status |
| --- | --- | --- | --- |
| M1 | MCP | Command access was a per-screen list in code. Replaced by commands found in the rendered toolbar plus operator `action_policy` (release, process, delete, void refused by default). | done |
| M2 | MCP | Mutation results carried a full screen snapshot (about 30 KB each). They now return changed fields, validation, and a compact summary. | done |
| M3 | MCP | References repeated eight fields per control. A reference now needs `tab_id`, `screen_id`, and `name`. | done |
| M4 | MCP | An action returned `unknown` and needed a separate read. `invoke_action` accepts `expect {field, value}` and returns `confirmed`. | done |
| M5 | MCP | An action failed with `control_unavailable` on a brief cover during rerender. It now retries inside the tool. | done |
| M6 | MCP | The first open of a lookup returned `lookup_loading`. The internal wait is longer. No `lookup_loading` in run 2. | done |
| M7 | MCP | References from `open_screen` on a blank form were rejected as stale. The guard now accepts a `<NEW>` key. | done |
| M8 | MCP | A masked empty date was reported as a change. Mask placeholders now read as empty. | done |
| M9 | MCP | `stale_tab` after a backend restart did not say why. The message now names the cause and the fix. | done |
| M10 | MCP | Metrics were off by default. The example config enables them. `result_bytes` is part of the metrics. | done |
| M11 | MCP | Scenario-specific code: built-in keys, a template-dialog auto-confirm, an AR alias table. Removed. Keys are discovered or configured. Dialogs are returned to the caller. | done |
| M12 | MCP | The overview `inspect_screen` still returns a full reference per field. Return shared reference parts once per result. | done in 0.4.0 |
| M13 | MCP | `sign_in_demo` once returned `manual_sign_in` while the login was completing. Check the wait after submit. | done in 0.4.0 |
| M14 | MCP | A field's `role` and `editable` can differ between reads of the same field. Make the classification stable. | done in 0.4.0 |
| B1 to B3, B5, B6 | Base skill | Economy rules, result table, boundary rule, default sign-in, and removal of the scenario example. | done |
| B8 | Base skill | No evaluation set for skill behavior. Add general checks, for example select a lookup and verify dependents, filter a grid and check coverage, re-read after an unknown outcome. | done in 0.4.0 (references/checks.md) |

## Run 2: change order on a project budget (2026-12-13, backend 0.3.0)

Acceptance example: create a change order for the latest project, changing only the revenue budget. Result: change order `000020` saved and verified after a screen refresh (project, status On Hold, revenue change 500.00, commitment and cost totals 0.00). Nothing was released. The run used 20 tool calls and no direct Chrome input.

Confirmed working: key discovery on a screen the toolkit had never seen (`Document.RefNbr`), compact mutation results (about 1 KB instead of 30 KB), first-try lookup and save, no `lookup_loading` (M6 closed), tab selection and grid edit by column.

New defects. All are general. None depends on the change-order screen.

| ID | Level | Defect | Evidence | Proposed fix | Status |
| --- | --- | --- | --- | --- | --- |
| D3 | MCP | The facade keeps the tool schemas it loaded at its start. After the backend was updated and restarted, the client still validated against the old contract: eight required reference fields, no `scope=dialog`, no `expect`. Nothing signals the mismatch. | `set_field` schema loaded after the restart still listed `base_url`, `view`, `container`, `label`, `role` as required. | The facade reports its contract version, `/status` reports the backend's, and a mismatch returns a clear "reconnect the MCP server" error. Consider the facade reading the catalog from the backend and sending `tools/list_changed`. | done in 0.4.0 |
| D4 | MCP | `changed_fields` identifies a field by name, view, container, label, and role. A field that becomes read-only changes its role from `text` to `field`, so its change disappears from the result. | Customer filled from the project but absent from `changed_fields`. | Identify a field by view, container, and name when a name exists. Use role and label only as a fallback. | done in 0.4.0 |
| D7 | MCP | `invoke_action` decides that a transition happened from fields, dialog, errors, and Save state. It ignores grid changes, so adding a grid row ends in `action_dispatched / unknown` although the row exists. | Grid `insert` returned `unknown`, the row was there. | Include row count and first-row signature of the grids in the transition test. Return `grid_changed` with the row count. | done in 0.4.0 |
| D8 | MCP | A new grid row has no business key (`rendered_key: null`, key columns empty), and key values must be non-empty. The row can be addressed only through another column that happens to be unique. | New row addressed by `AccountGroupID`, then by the value just written. | Address a row by `index` as well as by key. Return the index and a row reference from a row-adding action. | done in 0.4.0 |
| D9 | MCP | `set_grid_cell` returned `grid_edit_unconfirmed` for an edit that was committed. It also does not report dependent changes in the row. | `Amount` committed (500.00), revised amount and description changed, result said `unknown`. | Verify by re-reading the same row by index. Return the changed cells of the row, like `set_field` does for fields. | done in 0.4.0 |
| D5 | MCP | The label of a grid can be the caption of a button inside it. | Grid `RevenueBudgetGrid` was labeled "View Change Request Details". | Take the label from the grid or its tab header, not from a command inside it. | done in 0.4.0 |
| D6 | MCP | The container of a grid and the container of its commands differ for the same grid, so a filter by the grid's container returns no commands. | Container `RevenueBudget_RevenueBudgetGrid` for the grid, `RevenueBudgetGrid` for its commands. | Report one identifier for both, or accept either in `target.container` and `container`. | done in 0.4.0 |
| D1 | MCP | `find_screen` returns a candidate with `screen_id: null`, so the match cannot be verified. | Candidate "Change Orders" for a query by ScreenID. | Return the ScreenID from the item's link when present, otherwise say it is unverified. | done in 0.4.0 |
| D10 | MCP | Every `read_grid` repeats metadata of all columns and the grid reference. For one row that is more than twice the row data. | 27 columns echoed for a one-row grid. | Return column metadata only on request or when it changes. Add `columns` to select the returned columns. | done in 0.4.0 |
| D11 | MCP | `open_screen` and `new_record` still return a full snapshot with a reference per field (10 to 14 KB). | Same as M12. | Merge with M12 and A8. Return a compact summary by default. | done in 0.4.0 |
| D12 | MCP | The action list includes toolbar entries with an empty name and an empty label. They cannot be addressed or understood. | Two empty form entries, and many entries without a label. | Skip entries without identity, or return their position and icon class. | done in 0.4.0 |
| D13 | MCP | A blank keyed form returns `record_ref: null`. The caller must know to call `new_record`. | `open_screen` on an empty form. | Say so in the result: `state: "blank_form"` with the hint `new_record`. | done in 0.4.0 |
| B9 | Base skill | The skill does not say that only the grids of the active screen tab are visible, so a grid on another tab needs `select_tab` first. | The revenue grid appeared only after the tab was selected. | Add to the controls reference. | done in 0.4.0 |
| B10 | Base skill | The skill does not describe how to add a row to a grid and address it (insert, then edit by key or index, then check totals). | The sequence was found by trial. | Add a general "grid row" section once D8 is fixed. | done in 0.4.0 |

### Implementation notes (0.4.0)

- D3: `/health` and `/status` report a catalog hash. The facade compares it before each call and answers `contract_mismatch`.
- D13 is returned as `form: "blank"` with a `hint`, not as a new `state`, so that `require_ready` stays unchanged.
- D5: a grid label comes from the grid's own attributes or its screen tab. When none exists it is empty rather than a button caption.
- M14: a field's `role` now comes from its control kind. `editable` is an observation of the current state and can change legitimately.
- A8 and D11: a result carries one `ref`. The per-control `ref` was removed. The tests and `scripts/project_smoke.py` build a control reference from it.
- A4 and A5: `action_policy.profile` and the one-way `set_tab_mode`. A read-only tab still allows record navigation (`first`, `previous`, `next`, `last`, `refresh`) and the dialog replies `cancel`, `close`, `no`.
- A6: `get_evidence` is bounded to 200 entries and omits entered values.
- Live checks on the QA stand, 2026-12-13: role stability, grid label, `grid_state`, grid action container, and row addressing by index were checked through CDP. The full tool flow needs a backend restart and an MCP reconnect.

### Run 3 findings

| ID | Level | Finding | Status |
| --- | --- | --- | --- |
| D14 | MCP | The facade sent normalized references to the backend with `base_url: null`, which the backend rejected as `invalid_arguments`. Short references never worked end to end. The default is removed and a test validates the normalized arguments twice. | done |
| D15 | MCP | `get_screen_help(topic=...)` stayed `help_pending` for a section link, even with `wait_ms=8000`. Open question: the link may open a new Wiki page. | open |
| D16 | MCP | `find_screen` returns `screen_id: null` for every menu entry, so a caption search cannot verify identity. `open=true` returns `opened_screen_id` after the click. | accepted |
| D17 | MCP | `expect` and `wait_for` did not match a field whose technical name has a prefix (`Document.Status`) when the caller gave the short name (`Status`). A name now matches with or without its dotted prefix. A new field row in `changed_fields` and `grid_changed` worked as designed in this run. | done |
| B11 | Base skill | The Primary List convention was missing from the base skill. Added to `references/navigation.md`. | done |

Run 3 outcome (2026-12-13, backend 0.4.0): cost projection by date `000001` for project `PR00000034` was created from the Primary List, saved, lines loaded (6), hold removed, and released. `Release` returned `confirmed` and a screen refresh showed Released. Default policy is now `full`. Observation: after the refresh the grid reported 0 rows right away (`counts.grids[].rows`). It may load after the form. Re-check with `wait_for(grid_rows)` before concluding that a grid is empty.

Not exercised in this run: `scope=dialog`, `expect`, and short references, because of D3. Retest after reconnecting the MCP server. The "Add Budget Lines" command opens a dialog and is a good case for it.

## Abstraction candidates

| ID | Candidate | Why it is general | Level | Status |
| --- | --- | --- | --- | --- |
| A1 | **Wait for a state.** One tool that waits for a field value, a closed dialog, a row count, or a changed operation status. | Today each tool has its own wait. `expect` covers one case. | MCP | done in 0.4.0 |
| A2 | **Screen diagnostics.** One call returning ScreenID, context, active errors and warnings, visible Trace entries, and operation state. | Every analysis of a problem starts with the same evidence. | MCP | done in 0.4.0 |
| A3 | **Record read.** Header values, values by screen tab, and bounded grid rows in one call with a detail level. | Replaces the sequence select tab, inspect, read grid. | MCP | done in 0.4.0 |
| A4 | **Policy profiles.** Named operator levels such as `read_only`, `edit`, `edit_and_process`, instead of command lists. | Safe default for analysis work. | MCP | done in 0.4.0 |
| A5 | **Read-only tab.** A mode that refuses every mutation on a tab regardless of policy. | Guarantees that an analysis session changes nothing. | MCP | done in 0.4.0 |
| A6 | **Evidence trail.** A bounded log of the calls and observations in a session, returned on request. | Lets an agent cite what it saw. Supports review of a conclusion. | MCP | done in 0.4.0 |
| A7 | **Response budget.** A caller-set size limit with an explicit "truncated, narrow the target" marker on every read tool. | Makes cost predictable. | MCP | done in 0.4.0 |
| A8 | **Shared reference.** One record reference per result, with controls addressed by name. | Finishes M3 and M12 for overview reads. | MCP | done in 0.4.0 |
| A9 | **Escalation rules.** A base skill reference on when to stop and ask: unsaved changes, access denied, unexpected dialog, policy refusal. | These situations occur on every screen. | Base skill | done in 0.4.0 |
| A10 | **Localization and rights.** A base skill reference on how visible captions, missing screens, and hidden commands vary by language and role. | Applies to every screen. | Base skill | done in 0.4.0 |
| A11 | **Navigation patterns.** A base skill reference on list versus form, Generic Inquiry substitution, record links that open a new tab. | General Modern UI behavior. | Base skill | done in 0.4.0 |
| A13 | **General fallback primitives.** Two scoped tools for the case where a specialized tool cannot act: `read_visible(scope)` returns the rendered text and controls of the active dialog, section, or container, and `press_control(target, expect)` clicks one visible control by role and label inside a scope. Both keep every guard: record context, read-only tab, action policy by label, verification of the result. Each specialized failure state names its fallback in the result (`fallback: "press_control"`). | AGENTS.md requires a standard path and a fallback for every baseline interaction. Today the fallback is a column of text in the skill, and it points to a browser channel that concept rule 3 forbids. | MCP and base skill | done in 0.5.0 |
| A14 | **Settled-read guard.** A count or value read right after navigation, save, or an action can precede the data. Results report grids as `rows: null, state: "loading"` until the grid has rendered or shown its empty marker. The skill states the rule: zero rows, an empty field, or an unchanged value is not a conclusion until `wait_for` or a second read confirms it. | The run on 2026-12-13 reported a released projection with 0 grid rows right after a refresh. | MCP and base skill | done in 0.5.0 |
| A12 | **Support-request analysis skill.** Collect context from the screen, Trace, version, and Help, then state findings with evidence. | An applied skill. It is out of scope for this project but needs A2, A5, and A6 first. | Layer 3 | out of scope (applied skill) |

## Suggested order

1. M12, M13, M14, then re-measure M6 after the backend restart.
2. A5 and A4, because they make a read-only analysis session safe.
3. A2 and A3, which cut the number of calls for analysis.
4. A1, A7, and A8, which reduce cost and waiting.
5. A9 to A11 in the base skill, together with B8.
6. A12 after the items above.

## How to use this file

Add a finding with an ID, the level, and a status. Move an item to done only after a test or a live check. A candidate that turns out to depend on a scenario is rejected and recorded here with the reason.

## Notes on 0.5.0

- A14 was confirmed live: the grid of the released projection showed 0 rows right after the refresh and 6 rows a moment later. The summary now reports such a grid as loading (`rows: null`, `settling`), `wait_for(grid_rows)` waits for a settled grid, and `read_grid` marks `empty_confirmed: false`.
- A13: `read_visible` and `press_control` were checked in Chrome with the DOM adapter (control listing, caption lookup, no match). The full tool flow needs the backend restart and `/mcp`.
- In the live check the description of projection `000001` read "MCP review run 2026-12-13 billing", not the text this run saved. Check which record the tab showed before relying on it.

## Run 4: workspace pilot

| # | Layer | Finding | Status |
| --- | --- | --- | --- |
| D18 | MCP | A support request supplies a login for a test stand, but `sign_in_demo` accepted only a configured profile. `sign_in_demo` now takes `username` and `password` in the call, for the site open in the tab, with `inline_credentials` as the operator switch. | done in 0.5.1 |

## Workspace feedback on 2026-12-14

- The 0.6.1 retest on Sales Demo build 27.150.0017 verified boolean checkbox reads and writes in both Add Budget Lines grids. The unchanged and stale-reference paths remain fixture regression checks.
- Reading, editing, and quick search worked in the active dialog using the observed `dialog_ref`. The retest also confirmed refusal of a reference to a grid behind the active dialog.
- Live verification of the follow-up confirmed numeric grid edits that return `updated` and exit the inline editor. A Cost dialog closed late after one click and the selected line appeared exactly once. The MCP reports the pending dialog command and guards against resending it. The cause of the application delay and the large dialog-grid read timeout remain open. See the [follow-up plan and verification](../implementation/workspace-feedback-remediation-plan.md#dialog-and-grid-edit-verification).
- The workspace accepted 0.6.2 after a Change Order retest. The Cost dialog returned a pending result and finished after a follow-up wait, with one line added. The Cost Projection and WIP workflows exposed a critical focus defect in form editing, plus gaps in dropdown commit, filters, validation, readiness, and long-grid traversal. The [current remediation plan](../implementation/workspace-0.6.2-feedback-plan.md) prioritizes focus safety and covers the remaining findings from both scenarios.
- The remediation is implemented and has Chrome fixture coverage for the affected controls. The live Change Order and WIP acceptance checks remain open. [Implementation and verification](../implementation/workspace-0.6.2-feedback-plan.md#implementation-and-verification)

## Long-scenario feedback on 0.6.3

The Cost Projection and project billing retests confirmed the focus fix, posting-level choices, paged reads, Help follow-up, and command dispatch evidence. The next work addresses unconfirmed date commits, popup recovery, blank and draft form states, virtual grids, validation attribution, and linked-record transitions. The WIP release hit an inactive financial period on the test stand. [Remediation plan and acceptance checks](../implementation/workspace-0.6.3-feedback-plan.md)

## Comprehensive S6 feedback on 0.6.4

The two-run test exposed wrong-editor input, incomplete record identities, a writable child of a read-only tab, lost edits after Save, incomplete grid coverage, unsupported inline selectors and choices, and blocked dialog recovery. S6 also identified places where skill instructions can reduce repeated attempts and clarify what tool results prove. The plan records the fix sequence, evidence gaps, skill changes, and acceptance checks. [S6 remediation plan](../implementation/workspace-0.6.4-s6-remediation-plan.md)

The post-remediation review prioritizes identity proof after Primary List navigation and live Save verification over lower-impact grid and metadata findings. The follow-up plan records the limits, workarounds, and backend handoff for both clients. [S6 review work plan](../implementation/workspace-0.6.4-s6-review-plan.md)

## Project and Construction E2E feedback in `claude-acwl`

Open. The December 15–16 run adds work on Save persistence in off-tab grids, exact-row deletion and form Delete acceptance, blocked-tab recovery, and missing editor paths. The plan maps the E2E findings to implementation, skill changes, and acceptance checks for both clients. [Run review](../implementation/claude-acwl-projects-construction-e2e-review.md) · [Remediation plan](../implementation/claude-acwl-projects-construction-remediation-plan.md)

Version 0.6.7 was installed in both workspaces and passed the local fixture and delivery checks. The QA replay remains open until the standalone backends are available. [Release evidence](../delivery/workspace-0.6.7.md#verification)

Version 0.6.8 expands verified app state, grid commits and Save checks, keyed navigation, toolbar menus, and operation destinations. The full Projects & Construction replay and deferred D6 and D16 checks remain tracked in the remediation register. [Release notes](../delivery/workspace-0.6.8.md) · [Remediation register](../implementation/0.6.8-live-remediation.md)

The December 17–20 Codex feedback and the earlier Claude replay add work on committed and persisted values, command correlation, dialog field input, and report and shell coverage. The joint plan tracks these findings and the pending live Claude replay on the installed 0.6.8 package. [ACWL feedback remediation plan](../implementation/acwl-0.6.8-feedback-plan.md)

Version 0.6.9 delivers Business Date, organization selection, Settings discovery, and Get Link. The remaining items stay in the shared ACWL plan. [Release notes](../delivery/workspace-0.6.9.md)

## Technical review of 0.5.1

Reviewed `5fbe7c9..b58aac8` against the [concept](concept.md) and [project contract](../../AGENTS.md). Both clients use the same Python facade and tool catalog. Chrome and DOM interaction stay in the backend. The old per-screen action table, project key defaults and template-specific dialog reply have been removed. Keep that separation when addressing the findings below.

Implementation order, dependencies, and release checks are in the [review remediation plan](../implementation/review-remediation-plan.md).

The 0.6.0 implementation addresses R01 through R16. The verification record in the plan tracks local regression coverage and pending live acceptance.

### High priority

| ID | Finding and consequence | Acceptance check |
| --- | --- | --- |
| R01 | `invoke_action(expect=…)` reports `confirmed` when the wait ends on a terminal UI state. The common wait returns success for either a terminal observation or a satisfied predicate. The caller treats either as proof. A fixture returned `confirmed` after session expiry with no fields present. [Action result](../../acumatica_proxy/modern.py#L379) | Expire the session after dispatch. Return the terminal state and an unknown outcome. Only confirm a uniquely identified expected field on the intended screen and record. |
| R02 | Command policy checks the caller's spelling before the DOM resolves a control. The DOM accepts technical names, captions and other labels for the same button. A localized caption can therefore dispatch a command that the operator denied by technical name. The dedicated Insert and Save paths also check only the read-only flag. [Policy](../../acumatica_proxy/modern.py#L326) · [DOM matching](../../acumatica_proxy/dom/modern.js#L427) · [Save](../../acumatica_proxy/modern.py#L866) | Resolve the canonical action and scope before dispatch and apply the same policy to every entry point. Test a technical name and a different localized caption on the toolbar and through the fallback, plus a denied dedicated Save. |
| R03 | A tab can report `read_only` while a previously queued edit still executes. Write authorization happens before acquiring the tab lock, and the mode switch does not take that lock. A CDP reconnect also clears the tab map and assigns a new public ID to the same Chrome target. The mode is stored against the old ID. [Mode switch](../../acumatica_proxy/modern.py#L225) · [Edit](../../acumatica_proxy/modern.py#L708) · [Reconnect](../../acumatica_proxy/browser.py#L274) | Serialize mode changes with dispatch. Once the switch returns, allow no pending write to execute. Reconnect to the same browser target during the backend run and verify the restriction still holds. |
| R04 | A shared control reference drops the site and has no tenant, company or branch binding. When the same tab changes to another site or tenant with the same ScreenID and key, the guard compares against the newly observed context. An edit obtained from the old session can affect the new one. For call-level sign-in the backend similarly derives the destination solely from the current tab. If another client navigated it to a different recognized stand, a valid login form there satisfies the check. [Reference guard](../../acumatica_proxy/modern.py#L258) · [Call-level sign-in](../../acumatica_proxy/training.py#L114) | Keep one shared context binding per snapshot. Reject stale references even when record numbers coincide. Bind call-level credentials to the caller's intended base URL, including its virtual directory, before any input. |
| R05 | `open_record` treats one matching component as proof of a composite key and accepts suffix matches between field names. A local fixture requesting both type and number returned `opened` when the card exposed only the number. [Card verification](../../acumatica_proxy/grid.py#L436) | Require an unambiguous mapping and matching values for every required key component. Report `record_context_unverified` for partial or ambiguous evidence. |
| R06 | `set_grid_cell` discards an observed business key once it has a row index. When a sorted or virtualized grid reorders after editing, the re-read can inspect a different business row and attribute its values to the edit. [Grid edit](../../acumatica_proxy/grid.py#L69) | Re-resolve the business key for keyed edits. Exercise a reordered grid with two rows having the same edited value. Report an unknown outcome if the target row can no longer be identified. |
| R07 | The base skill's recovery table instructs the agent to repeat the call after a backend timeout or disconnection. A failed POST can already have committed, and the facade explicitly marks its outcome `unknown`. Repeating a processing action can apply it twice. [Recovery table](../../skills/acumatica-site/references/results.md#L31) · [Transport outcome](../../acumatica_mcp/backend.py#L30) | Distinguish a pre-dispatch failure from an interrupted write. In a skill check, lose the reply after a successful changing action and verify the agent reads the original record and operation before deciding whether to retry. |
| R08 | Two clean workspace installs create independent tokens for the same loopback port. Each registered facade reads its own workspace config. Only the facade with the running backend's token can authenticate. Offline tool discovery succeeds in both and masks the difference. [Provisioning](../../deploy/Install-Workspace.ps1#L118) · [Registration](../../deploy/Install-Workspace.ps1#L179) | Support an explicit shared backend connection in delivery. Install both clients in separate workspaces, keep one backend process running, and complete an authenticated call through each facade. |
| R09 | The generic visible read omits password inputs from its editor selector but does not apply the sensitive-field rules used by the normal snapshot. Text controls marked sensitive can therefore expose their values in the fallback. Separately, evidence stores raw validation messages, which can echo rejected input into a shared backend log. [Snapshot filtering](../../acumatica_proxy/dom/modern.js#L128) · [Visible read](../../acumatica_proxy/dom/modern.js#L454) · [Evidence](../../acumatica_proxy/evidence.py#L33) | Apply the same redaction to visible text and controls. Keep validation categories or field identifiers in evidence. Use synthetic markers in a sensitive field and a validation message, and verify their absence from both public outputs. |
| R10 | The installer's obsolete-file cleanup derives deletion paths directly from the destination workspace's previous delivery ledger. It does not check the resolved path against the permitted delivery roots or the protected local state. A malformed ledger can select a file outside the managed delivery. [Cleanup](../../deploy/Install-Workspace.ps1#L109) | Validate ledger destinations against the managed roots before any removal, including forced updates. Reject an invalid ledger before changing the workspace. |

### Contract, coverage and cost

| ID | Finding and consequence | Acceptance check |
| --- | --- | --- |
| R11 | The backend adds `fallback`, ambiguity candidates and dialog details to errors. The facade reconstructs the exception with only `code`, `message` and `outcome`. The current fallback test ends at the backend, so agents never see the hint the skill expects. [Facade](../../acumatica_mcp/backend.py#L44) · [Backend test](../../tests/test_toolkit_features.py#L268) | Pass the documented structured fields through the stdio boundary. Exercise a covered control, ambiguous controls and an active dialog through a facade process and assert the resulting context. |
| R12 | The same click fallback is advertised for unsupported text and grid editors. `read_visible` can list a text input and `press_control` can click certain controls. Neither accepts replacement text. The base skill's general path for entering a value therefore cannot complete on a customized editor. [Fallback map](../../acumatica_proxy/server.py#L21) · [Fallback roles](../../acumatica_proxy/dom/modern.js#L409) · [Controls skill](../../skills/acumatica-site/references/controls.md) | On a fixture with a labeled text editor outside the standard adapter, either enter and verify a value through a scoped, guarded fallback or report the unsupported capability explicitly. Give each failure an applicable fallback. |
| R13 | `read_record` drops `empty_confirmed` and `coverage_reason` from its nested grids. A cold grid therefore looks empty in the aggregate even though the direct read explicitly reports uncertainty. It also assigns everything visible on entry to `header`, so a requested tab that is already active can appear empty under its own name. [Section aggregation](../../acumatica_proxy/grid.py#L250) · [Header assembly](../../acumatica_proxy/grid.py#L275) | Compare a direct and aggregate read of the same unsettled grid. Repeat from two different starting tabs and verify that the same sections own the same fields and rows. |
| R14 | `find_screen(open=true)` clicks a sole partial-caption candidate and accepts any changed ScreenID as the destination. The published contract promises a unique exact match. The shell also caps candidates before the backend checks uniqueness. [Search result](../../acumatica_proxy/sites.py#L324) · [Shell search](../../acumatica_proxy/dom/shell.js) | Leave the current screen in place for one partial match or unproven uniqueness. Open a unique exact match and verify the destination identity when one was available before the click. |
| R15 | A 1,000-byte budget on a single row containing ten 380-character cells returned 4,246 serialized bytes. The column list shrank to one name while the row retained all ten cells. The budget skips single-element lists and adds markers and optional metrics after sizing. Some reads, including `get_evidence`, do not accept the documented argument. [Response size limit](../../acumatica_proxy/response_size.py#L25) · [Metrics](../../acumatica_proxy/server.py#L68) · [Catalog](../../acumatica_contract/__init__.py) | Check the final structured result size with metrics enabled, a wide single row and a nested record. Return a bounded, marked result with accurate coverage and matching column metadata. Specify which tools implement the budget consistently in code and docs. |
| R16 | The benchmark still looks for a per-grid `ref`. The snapshot now has one shared `ref`, so supplying a valid visible grid to `--grid` raises `KeyError` before the 50-row measurement. The project smoke example similarly accepts only `updated` or `unchanged` after template selection, although the new general adapter deliberately returns a confirmation dialog to its caller. [Benchmark](../../scripts/benchmark.py#L58) · [Smoke example](../../scripts/project_smoke.py#L106) | Run the benchmark with a visible grid. Exercise the smoke example on a fixture that asks for template confirmation and verify persistence after refresh. Handle the expected business decision in the acceptance example. |

### Verification and layer ownership

- On Windows with Python 3.14.4, discovery ran 89 tests. The 86 enabled tests passed with the temporary directory inside the writable workspace. Three opt-in installed-Chrome tests were skipped. The default Windows temporary directory denied creation of the delivery fixture's `.codex` subdirectory on the first run.
- Local fixture probes exercised the actual action wait, composite-key comparison, grid aggregation, HTTP-client error decoding and byte-budget functions. Two scratch installations produced the same port and different credentials. This review used no live ERP records. Compatibility of the revised workflows with both interactive agents on the same live backend remains an acceptance check.
- Keep target resolution, policy, identity checks, uncertainty markers and wire results in MCP. Keep timeout recovery decisions, follow-up after LongRun, and interpretation of Help and Trace in the base skill. The support-request offer rule and the source of a request's site URL describe the consuming workspace workflow and can live in its router. The toolkit's base skill can retain the general rule for obtaining permission and selecting the intended site. [Offer rule](../../skills/acumatica-site/references/offering.md) · [Delivered router](../../deploy/snippets/router.md)

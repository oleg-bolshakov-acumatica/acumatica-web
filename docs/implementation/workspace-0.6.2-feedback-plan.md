# Web MCP remediation after the 0.6.2 workspace pilot

The consolidated December 14 feedback covers Change Orders on `PM308000` and the Cost Projection by Date to Project WIP Adjustment workflow on `PM305500` and `PM305600`. The workspace used Web MCP 0.6.2 from source commit `e915d1e` with Claude Code, managed Chrome, and Sales Demo build 27.150.0017. Product source inspection used the engineering checkout at 26.191.0491. Verify the relevant DOM behavior on the target build before promoting a selector or readiness signal.

The 0.6.2 changes were accepted. The retest verified numeric grid edits, dialog button captions (F5), and a delayed close that added the selected row once (F3). Checkbox cells (F1) and dialog-grid references (F2) had already passed on 0.6.1. Retain all of these paths in regression coverage. Keep the facade and backend version check from F8. The delay mechanism from F3a remains unproven. [Previous plan and verification](workspace-feedback-remediation-plan.md#dialog-and-grid-edit-verification)

The implementation stays within Python, the stdio facade, and Chrome CDP. Use the named screens as test cases for the same Modern UI components across builds. Keep operator workflows and recovery decisions in the base skill.

## Order of work

| Priority | Feedback | Deliverable |
| --- | --- | --- |
| P0 | W1 | Guard focus and record identity along every form text-entry path. Make the outcome of an interrupted input explicit. |
| P1 | W2, F4/W6, M1, M2, C1 | Share the dropdown resolver between form choices and column filters, with verified selection, commit, and popup cleanup. |
| P1 | W3 | Collect visible grid-cell and row validation and distinguish it from warnings. |
| P1 | W7, F6, M3, C3 | Distinguish shell arrival, a writable record or draft, and settling content. Associate refresh with a verified persisted key when available. |
| P1 | W5 | Traverse paged and virtual grids within a budget and report the evidence for coverage and totals. |
| P2 | W4, M4, M5, C5 | Report command dispatch evidence and verified outcomes. Improve follow-up for quick search, cold grids, and late dialogs. |
| P3 | F7, C2, C4 | Complete Help navigation and improve selector and policy observability. |

## 1. Guard text input and record identity

**Evidence.** Four W1 attempts reached the record key on entry forms, including the visible-textbox fallback. The code hit-tests a point, then clicks, selects, and types without checking the active editor. The confirmation waits for the original record reference and can time out even when the changed key is visible. The product keyboard service provides a plausible focus reset during repaint. Capture the actual event sequence on the target build. [Browser input](../../acumatica_proxy/browser.py#L136) · [Edit confirmation](../../acumatica_proxy/modern.py#L772)

1. Capture the exact field and editor, tab, frame, screen, record or draft, and active container. After clicking, verify that the editor owns focus through the frame chain. Recheck after select-all and before text insertion. Apply this guard to the normal and visible-editor paths. Verify other consumers of the shared text-input helper before adopting it there.
2. Resolve and focus the same visible editor again within a short pre-input budget if focus moves. Add a fixture for focus changing after the last check and before a native input event. If the check and CDP delivery leave a reproducible race, test a scoped and temporary browser-side input guard against that race before calling the edge case covered.
3. Before any value input, reject mismatched focus with a specific result such as `field_focus_unconfirmed` and `outcome=not_applied`. After input begins, identify an observed unintended key change promptly and return `edit_misdirected` with the changed fields and an uncertain outcome. Preserve verified dependent-field changes for successful edits. Keep explicit key entry on the intended draft working and check focus again before the commit gesture.
4. Update the skill to reread the screen and key after uncertain input, resolve unexpected changes, and use a fresh reference for another edit. Keep Save as a separate guarded action.

**Acceptance.** Use a text input and a multiline description on a fresh draft and an existing test record. Drive focus changes after click, after select-all, and during a late repaint. Test a replaced editor, a covered editor, same-origin frame ownership, and an intentional draft key edit. Verify that focus lost before insertion leaves the target and key intact, that actual misdirection is surfaced with evidence, and that legitimate dependent changes still return `updated`.

## 2. Share dropdown selection and repair column filters

**Evidence.** W2 observed new display text and an old input value. The choice path clicks an option and immediately confirms against the editable input. Product source shows a separate rendered selection and a commit step for deferred choices. F4/W6 use the same portal component, with a different option locator and some mismatched captions. [Field choice](../../acumatica_proxy/modern.py#L883) · [Filter flow](../../acumatica_proxy/grid.py#L367) · [Portal locators](../../acumatica_proxy/dom/modern.js#L608)

1. Introduce a shared Modern UI resolver that binds the opener, its owned pane, and the selected option. Prefer stable semantic values when rendered. Match the exact visible caption when needed, excluding the duplicate `.ddItem--testdummy` text. Report zero or multiple matches and observed options. Preserve native selects and accessible custom pickers.
2. Read the selected value and caption from the rendered selection, such as `valueattr` and `valuetextattr`, before opening the pane. Return `unchanged` for the established committed value. After a selection, observe the display change and complete editing with the appropriate scoped gesture for deferred choices. Verify the committed value, dependencies, and validation separately. A dirty or enabled Save state is supporting evidence where applicable.
3. For column filters, read available conditions for the actual column type. Reuse an already selected condition. Use the correct rendered condition captions, including the product's “Is Greater Than” and “Is Less Than” variants, or a verified semantic value. Route localized captions through the same resolver. Where a column offers only Contains, return its supported conditions for an unsupported Equals request. Design typed arguments and tests before exposing additional operators such as Between and Is Empty.
4. Use the same focus check for any filter value text input. After Apply, verify the filter state. On a failure before Apply, close only the filter popup opened by the call using its observed Cancel and confirm return to the original screen or parent dialog. Treat a selection or Apply with uncertain outcome as a follow-up read. Represent popup cleanup and the write outcome separately.
5. Improve `read_visible` for repeated container names in the active scope. Aggregate read results across matching elements with stable origins and deduplicated controls. For writes, retain unique target resolution. Report the owning field caption and editor role separately from its current displayed value so the fallback can address the same control.

**Acceptance.** Change the WIP posting level using its observed option and verify it after Save and reopen on a dedicated test record. Exercise disabled and duplicate options, switching between adjacent dropdowns, a localized caption, and an immediate-apply choice. Apply Contains when already selected, handle Equals where the column supports it, and apply a numeric comparison. On malformed or unsupported conditions, verify cleanup and immediately read the original grid. Cover a filter popup inside a dialog with a verified parent reference.

## 3. Report grid and form validation

Collect the standard numeric `data-error-level` values and rendered icon and tooltip variants in the same scope as form validation. Classify Error and RowError separately from warnings. Deduplicate cell, row, icon, and wrapper signals. Attach the observed grid, column, and row reference or business key when available, with bounded and redacted messages.

Share these signals between action results, edit results, screen inspection, and `diagnose_screen`. For an unresolved action, offer the existing scoped Trace path when rendered validation supplies insufficient evidence. Attribute a Trace entry to the action only when the correlation evidence supports it. [Current validation locators](../../acumatica_proxy/dom/modern.js#L226) · [Diagnostics and Trace](../../acumatica_proxy/diagnostics.py#L149)

**Acceptance.** Trigger the observed missing-account validation on a test WIP adjustment. The result names the visible grid and field when rendered, keeps the document on hold, and exposes the validation without opening Trace when the DOM provides it. Cover row-only errors, ordinary warnings, duplicate icons, and validation outside the rendered window.

## 4. Separate shell readiness from record and data readiness

1. Use distinct observations for shell and ScreenID arrival, an editable record or tracked draft, a genuine blank form, and an active grid or section that has settled. Use the current navigation epoch, rendered key or draft evidence, editor or grid cues, and request activity. In the cold path, verify a second compact observation when the content is still provisional. Keep the warm path responsive when the evidence is already conclusive.
2. Use that result in `open_screen`, `wait_for(idle)`, `new_record`, tab selection, and write guards. Return provisional context for inspection where useful. Require current record or draft evidence before producing a write-ready reference for a keyed form. Preserve navigation for unkeyed lists and Generic Inquiries.
3. On refresh, verify a persisted key when the backend has reliable saved-record evidence. For an unsaved draft or a key typed during an uncertain edit, retain the existing unsaved-changes guard and verify the resulting blank form, draft, or restored record after an authorized reload. Report a verified context difference promptly. Use explicit draft evidence and the configured field identity to handle different new-number symbols. Normalize mask padding only when the rendered mask establishes that it is padding.
4. Extend `read_record` and grid settlement checks to use the same readiness evidence after a tab switch or workflow action. Return a `settling` marker and the coverage actually observed when the header or first batch remains provisional. Verify any extra signal such as `pageLoaded` on the target build and keep the normal decision grounded in observable screen behavior. [Navigation](../../acumatica_proxy/modern.py#L648) · [Idle and row waits](../../acumatica_proxy/modern.py#L509) · [Record reads](../../acumatica_proxy/grid.py#L339)

**Acceptance.** Reproduce shell-first loading, a saved record restored late, a true blank form, a configurable draft marker, and a section that grows from one row. A provisional screen rejects mutation and continues to support inspection. Refresh of a saved record verifies its key. Refresh after resolution of an unsaved key returns the actual context promptly. Verify the accepted numeric edit and dialog flow again after these guard changes.

## 5. Traverse large grids and report honest coverage

1. Capture the visible pager, next-page availability, footer totals, row indexes, and scroller evidence. Measure the large-read timeout separately in the initial DOM sample and the scroll or page loop. Distinguish the end of the currently loaded window from a verified end of data. Read total rows from a trustworthy rendered indicator. When evidence is incomplete, report an unknown total or unknown continuation.
2. Build one bounded traversal for ordinary and dialog grids. Use native scrolling and a uniquely resolved pager when present. Verify progress through row or page identity and stop on stale scope, reorder, repeated data, or the call budget. Preserve verified partial rows and a coverage reason across recoverable timeouts. Project selected columns early while keeping row identifiers stable across projections. Prevent page-local indexes from identifying a different row after paging or virtualization.
3. Reuse this traversal for business-key discovery. Preserve the fast path for rendered rows, use supported narrowing first, and verify uniqueness before a changing action. For incomplete coverage, return the extent searched and the evidence for any candidate. Keep index-based edits tied to the exact observed row version. Use the verified column menu's sort command as the first fallback and evaluate a dedicated sort or find-row operation from measured reuse across screens.

**Acceptance.** Find the WIP line beyond the seven-row first window using the shared path. Exercise a paged grid, an infinite-scroll grid, a virtual grid without an observable total, and an active dialog grid. Test the original 60-row request and the report-grid 25- and 80-row requests. Return verified requested coverage or a useful partial result within the configured budget. Compare warm short-read p50 and p95, scroll steps, CDP calls, and response bytes to the 0.6.2 measurements. [Current grid traversal](../../acumatica_proxy/grid.py#L227)

## 6. Observe command dispatch and postconditions

1. Track observable progress across form, grid, and dialog commands. Distinguish a resolved control, a dispatched click, same-tab requests observed after that click, validation, and a verified transition or business postcondition. Keep network markers bounded and sanitized. Use explicit correlation evidence when available and label temporal observations accurately.
2. Reserve `not_applied` for a proven pre-dispatch failure. A dispatched click without a network event can still be queued or complete locally. Preserve an unknown outcome in that case. Apply the same rules to `press_control`. Keep the existing pending-dialog guard and use explicit validation or the intended record, grid, field, or dialog change to reconcile a prior command before considering a retry.
3. For quick search, report the observed rendered row count and its coverage after the requested filter settles. If the input updates ahead of the rows, report provisional coverage. Handle local filtering and callbacks that start after an initially idle sample. Route late dialog opening through the existing `wait_for(dialog_open)` path. Extend the skill with the follow-up for cold operations, client-only commands, and unknown outcomes.

**Acceptance.** Reproduce a fast command, a delayed Load Lines, an initially quiet callback, a visible validation failure, a client-only action, and a late-opening dialog. Verify that neither an unrelated request nor the absence of an immediate request implies a successful command or a safe retry. Reproduce the stale header case and confirm the later workflow status through the same record context. [Action dispatch and observation](../../acumatica_proxy/modern.py#L360)

## 7. Finish Help and improve platform diagnostics

- **F7.** Trace the exact topic from the section list through in-place anchor selection, frame navigation, or a new Help target. Follow the actual document or section identity across a same-title transition and reuse a target opened by the original click. Use one bounded deadline and report whether the topic is observed, unavailable, ambiguous, or still loading. Preserve same-site and allowed Help origin checks. Use the section list or verified Help link as the scoped fallback. [Help follow-up](../../acumatica_proxy/sites.py#L389)
- **C2.** Group shared component selectors and publish the verified build evidence for each behavior. Probe the affected capability from rendered markup and use its scoped fallback when supported. Include the build and actionable capability information in an unsupported-control result.
- **C4.** Expose the effective operator command profile and tab read-only mode in diagnostics and discovery. Keep any change to the default command policy as a separate decision for the operator.
- **C5.** Label the evidence behind pending work across all command scopes. Use visible editors, observed network requests, and remembered dispatches. Keep the product keyboard queue and dialog waiter as hypotheses until live diagnostics establish a cause.

## Acceptance and delivery

1. First release the focus fix after automated and real Chrome checks prevent wrong-field input in both standard and fallback paths. Preserve existing record, dialog, and read-only guards. Exercise the later stages with sanitized Modern UI fixtures, `python -m unittest discover`, and the same Chrome CDP path on Sales Demo build 27.150.0017.
2. Retest the accepted Change Order path through revenue and cost line addition, numeric edits, and verification of the resulting record. Retest Cost Projection by Date and WIP entry, filter application, long-grid row discovery, validation, and the affected Help topics. The WIP release check requires a test record with the necessary account setup. Use the reported missing-account case to verify the validation path and an appropriately configured test record for positive workflow completion.
3. Update the base skill references for controls, results, navigation, localization, and Help alongside their implemented stages. Verify each standard path and its scoped fallback against the same target and postcondition. Record focus, request, and timing evidence in `.session-notes/web-mcp/feedback.md` with secrets and entered values omitted.
4. Verify matching facade and backend packages in `codex-acwl` and `claude-acwl`, including delivery hashes, discovery, permissions, and the loaded catalog after backend startup and client reconnection. Run the new focus and result checks through both actual client configurations.

## Implementation and verification

| Feedback | Implemented behavior |
| --- | --- |
| W1 | Both form text paths bind input to the rendered editor. A temporary capture listener blocks a native input event sent after focus moves. An edit that visibly changes a different record key reports the observed change. |
| W2, F4/W6, M1, M2, C1 | Form choices and column filters share the owned option pane resolver. Selection and scoped commit precede confirmation. The column popup is scoped to the target grid, and a pre-Apply failure reports whether Cancel closed it. Visible reads combine matching sections and use their field captions. |
| W3 | Validation distinguishes errors from warnings and identifies the observed grid, column, and row when available. Diagnostics retain both kinds. |
| W7, F6, M3, C3 | A keyed form with unresolved identity returns a provisional state. The adapter handles explicit blank and new record evidence and operator-configured draft symbols. A selector in edit mode with a masked value ending in underscores does not establish a record key. Newly selected grid sections are sampled for stability. |
| W5 | Grid reads traverse the visible pager or virtual viewport within a budget. A row selected by a business key is resolved in the observed window. Totals and continuation are reported when the grid supplies evidence. |
| W4, M4, M5, C5 | Command results distinguish CDP dispatch from observed consequences and include same-tab request counts when known. A just-dispatched command with an unresolved result and a provisional quick-search count both give the agent a follow-up read. |
| F7, C2, C4 | Help follows same-title article transitions and can resume the original child-target lookup. Unsupported editor and filter errors carry the capability and cached build when available. Discovery and diagnostics report the effective policy and tab mode. |

Product source for the Acumatica component locators was checked in the engineering checkout. Chrome CDP checks used a temporary loopback fixture. They exercised focus resets after select-all and immediately before native insertion, deferred dropdown commit, numeric filter selection and cleanup, toolbar paging, cell and row validation, cold grid growth, provisional keys, a configured draft symbol, and contextual Help transitions including reuse of a delayed child target.

Test discovery passed 114 tests and skipped the three opt-in installed-Chrome cases. Both DOM adapters passed JavaScript syntax checks. Chrome reported `net::ERR_CONNECTION_REFUSED` at the configured QA login URL. Live Change Order and WIP acceptance, timing comparison with 0.6.2, and verification from the two delivered workspace packages remain open.

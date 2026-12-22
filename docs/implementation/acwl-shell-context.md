# Acumatica shell context and Settings

## Live mechanism

Chrome inspection on December 22, 2026 used the requested Sales Demo dashboard on QA 067 port `31113`, application and database build `27.150.0018`. The Business Date and organization controls belong to the outer `Main` shell. The Settings menu belongs to the active same-site screen frame.

- The desktop Business Date button holds the committed display in `data-date`. At a narrower viewport, the user menu provides a second opener for the same calendar. On this build the second opener's attribute can retain the old date after a change. The desktop button's attribute updates even at the narrower viewport. The calendar exposes the numbered month and year selects, in-month day cells, and the OK and Cancel buttons. Selecting a year recenters the available range. Reopening the calendar resets its pending choice to the committed date. Cancel can leave the hidden calendar showing the previous pending choice. The adapter verifies the effective header and opens the visible calendar again when the displayed format has more than one interpretation. [Selenium header calendar](../../../codex-acwl/tests/Selenium/Libraries1/PxPageHeader.cs#L322)
- The organization picker groups branches under their companies. A company with one selectable entry is rendered as a single-branch row. A separate company heading identifies a group and its child rows provide the branch targets. The rows display code and name. The adapter resolves an exact match within its parent company, verifies the selected header, and reports the coverage of the rendered tree. The selected single-branch header uses one visible caption for both scopes.
- The tab header updated after each approved change. A second already open tab retained its own date and organization. A newly opened tab had used the effective date at opening. Verify the header of each tab used in a workflow. A context change can reload the current screen and reset report or inquiry parameters, so screen references acquired before a toolkit change cannot be reused for writes. [Report parameter reset evidence](../../../codex-acwl/.session-notes/web-mcp/feedback.md#L104)

## Settings menu decisions

| Rendered entry | MCP support and follow-up |
| --- | --- |
| Screen ID | `inspect_shell(target="settings")` returns the exact displayed value, including any customization prefix. The response separately carries the verified navigation ScreenID. |
| Get Link | `inspect_shell(target="link")` reads the external link from the owned dialog and verifies the site and screen. The result retains a record key when all components match the open record, and otherwise returns a screen link. The focused dialog accepts Escape, with its rendered Cancel button as the scoped fallback. Sending is a separate action in Acumatica. |
| Trace and About | Existing `read_trace` and `get_site_info(source="about")` cover these entries. Settings discovery attaches those tool names to the rendered entries. |
| Access Rights | Candidate for a bounded, read-only view of the current screen's rights. The live click opened a child window for the rights screen. A follow-up should verify the opener, selected screen, applicable role scope, and coverage before returning rights. Keep role edits in their existing forms. |
| DAC Schema Browser | Candidate for a bounded schema read based on the visible DAC context. The live click opened a dedicated same-site DAC Browser page. Qualify its own row and field addressing before exposing a read. |
| Web Service and Profiler | The menu can report availability. An endpoint browser or performance capture needs its own read and verification contract. Trace covers the current support diagnostics path. |
| Select Project, Inspect Element, Edit Project, Manage Customizations | Customization workflow and developer UI state. Keep them out of the default shell command surface. |

## Acceptance evidence

- The shared facade read five visible companies and the separate branches of multi-branch companies. It selected a single-branch company, verified both displayed scopes, and restored the starting company and branch. Supplying only a multi-branch company returned `organization_branch_required` before dispatch.
- The same facade changed the test tab from `2026-12-22` to `2020-03-01` through the narrow-window Business Date path and restored the starting date. A reread and a same-value request confirmed the historical selection. A stale shell reference was refused. Both changing tools were refused in a read-only tab with zero CDP input calls.
- The Settings inspection returned the rendered entries. Get Link returned the verified screen URL and confirmed closure of the link dialog. The Chrome fixture exercises the recentering year list, exact date reading, link sanitization, stale form references, and organization and read-only guards. [Chrome test](../../tests/test_integration.py)
- The final `python -m unittest discover` run with `ACUMATICA_TEST_CHROME` passed all 170 tests. The candidate facade reports 31 tools through MCP revision `2025-11-25`.

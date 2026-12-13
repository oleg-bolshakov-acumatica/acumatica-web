# Result states

Every tool result carries a `state` or an `error.code`, and an `outcome` (`not_applied` or `unknown`) when relevant. Use this table to choose the next step. When the outcome is `unknown`, read the target before another write.

| State or code | Meaning | Next step |
| --- | --- | --- |
| `ready`, `updated`, `saved`, `confirmed`, `opened`, `selected` | Observed result matches the request | Continue. Verify only what the task depends on. |
| `stale_tab`, `stale_reference` | The tab or reference is no longer current | `list_sites` for the tab, then `inspect_screen` with a target for a fresh reference. |
| `site_unconfirmed`, `screen_loading`, `lookup_loading`, `busy` | The page or selector is still loading | Read the same tab or dialog again. Do not open another tab. |
| `login_required`, `manual_sign_in` | Not signed in, or sign-in is in progress | Check `get_site_info`. Use `sign_in_demo` on the training site, or ask the user for SSO or MFA. |
| `unsaved_changes` | The screen holds unsaved edits | Ask the user whether to save or discard. Do not navigate away. |
| `manual_dialog`, `dialog_open` | A dialog is waiting | Read `dialog_detail` (message and buttons). Answer with `invoke_action(scope="dialog", command=<button>)` only when the choice follows from the task. Otherwise ask the user. |
| `validation_failed` | Acumatica reported a field or form error | Read `validation`. Fix the value or report it. Do not save. |
| `ambiguous_control`, `ambiguous_lookup_key` | Several controls or rows match | Narrow with `view`, `container`, an exact technical name, or another key part. |
| `control_unavailable` | The control is hidden, disabled, or covered | Read `inspect_screen(target.kind="actions")` or the field. Check state and rights. Retry once after a rerender. |
| `action_not_supported`, `action_restricted` | The tool or operator policy does not allow it | Stop and report. Do not use another channel. |
| `record_context_changed`, `screen_changed` | The record, company, branch, or screen differs from the reference | Inspect again and confirm the intended record. |
| `action_dispatched`, `action_unconfirmed`, `save_unconfirmed`, `edit_unconfirmed`, `expectation_not_observed` | The input was sent, the result is not proven | Read the record, field, or status. Repeat only when the read shows no effect. |
| `unverified`, `candidate`, `opened` (`find_screen`) | The menu listed items without a verifiable ScreenID, one unconfirmed entry, or the entry was clicked | Do not treat a candidate as the screen. Use `open=true` or `open_screen`, then verify with `inspect_screen`. |
| `settling`, `rows: null`, `empty_confirmed: false` | A grid shows neither rows nor its empty marker, so it may not have rendered | Do not report it as empty. `wait_for(grid_rows)` or read again. |
| `fallback` in an error | A specialized tool could not act | `read_visible`, then `press_control` in the same scope. `visible_read` and `path: "fallback"` mark their results. |
| `read_only_tab` | The tab or the operator profile is read-only | Stop editing. Report the needed change to the user. |
| `contract_mismatch` | The MCP server and the backend publish different tools | Reconnect the MCP server (`/mcp` in Claude Code) or restart the agent, then retry. |
| `met`, `not_met` | A `wait_for` condition was reached, or the timeout ended | On `not_met`, read the `screen` summary. Do not assume the change happened. |
| `truncated` with `response_budget` | The result was cut to `max_bytes` | Narrow the target, lower the limit, or select fewer columns. |
| `form: "blank"` | A keyed form shows no record | Call `new_record`, or open a record. |
| `lookup_key_not_found`, `lookup_key_unconfirmed` | The selector search did not prove the key | Use `open_lookup` to see rendered keys, or the selector's own search. Check coverage before concluding absence. |

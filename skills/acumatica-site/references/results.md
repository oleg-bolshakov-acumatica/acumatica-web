# Result states

Every tool result carries a `state` or an `error.code`, and an `outcome` (`not_applied` or `unknown`) when relevant. Use this table to choose the next step. When the outcome is `unknown`, read the target before another write.

| State or code | Meaning | Next step |
| --- | --- | --- |
| `ready`, `updated`, `saved`, `confirmed`, `opened`, `selected` | Observed result matches the request | Continue. Verify only what the task depends on. |
| `stale_tab`, `stale_reference` | The tab or reference is no longer current | `list_sites` for the tab, then `inspect_screen` with a target for a fresh reference. |
| `site_unconfirmed`, `screen_loading`, `lookup_loading`, `busy` | The page or selector is still loading | Read the same tab or dialog again. Do not open another tab. |
| `login_required`, `manual_sign_in` | A login or manual step is needed | Follow [the sign-in procedure](sign-in.md). Ask the operator to handle SSO or MFA when required. |
| `training_profile_missing` | A training profile is unavailable | Ask about a profile explicitly named by the task. For an omitted profile, follow [the sign-in procedure](sign-in.md). |
| `training_tenant_required` | The form needs an exact tenant before entry | Ask for the tenant, using `tenant_choices` when available. Repeat with the same credential choice and the specified tenant. |
| `sign_in_rejected` | The sign-in form rejected the submitted login | Ask for the correct credentials. |
| `training_site_unknown` | The tab is not yet a recognized site (`site_unconfirmed` right after `open_site`) | Call `list_sites` until the tab shows `base_url` (the site can redirect, for example to https), then repeat `sign_in_demo`. |
| `inline_credentials_disabled` | The operator turned off call-level logins | Stop and ask the user to sign in or to configure a profile. |
| `unsaved_changes` | The screen holds unsaved edits | Ask the user whether to save or discard. Do not navigate away. |
| `manual_dialog`, `dialog_open` | A dialog is waiting | Read `dialog_detail` (message and buttons). Answer with `invoke_action(scope="dialog", command=<button>)` only when the choice follows from the task. Otherwise ask the user. |
| `validation_failed` | Acumatica reported a field, grid, or form error | Read `errors` or `validation`. For a grid edit, check `editor_left_open` before continuing. Resolve the validation before saving. |
| `ambiguous_control`, `ambiguous_lookup_key` | Several controls or rows match | Narrow with `view`, `container`, an exact technical name, or another key part. |
| `control_unavailable` | The control is missing, disabled, or covered | Check `obstruction` and `availability` when supplied. Read the same scope with `read_visible` or `diagnose_screen`. |
| `popup_close_unconfirmed` | A popup dismissal was dispatched without a verified close | Reread overlays in the same scope before attempting another command. |
| `action_not_supported`, `action_restricted` | The tool or operator policy does not allow it | Stop and report. Do not use another channel. |
| `record_context_changed`, `screen_changed` | The record, company, branch, or screen differs from the reference | Inspect again and confirm the intended record. |
| `record_settling`, `record_settling: true` | A keyed screen is visible while its record or draft is still unresolved | Keep the tab. Wait for the intended key or open a draft when the screen is ready. Inspect again before writing. |
| `record_opened`, `record_navigation_unconfirmed` | Navigation opened a verified record, or the destination or its key still needs confirmation | Use the returned `tab_id` and check `reason` if present. Wait for the exact key in that tab and verify `record_ref` before starting a write. |
| `record_context_unverified`, `record_link_changed` | The resolved link changed before dispatch, or the destination identity could not be tied to the selected record | Inspect the observed scope and verify the link and complete key before continuing. |
| `discarded_changes: true` with `previous_outcome: "unknown"` | The local dialog or draft was abandoned | Check the original operation and persisted record before any repeat. |
| `action_dispatched`, `action_unconfirmed`, `save_unconfirmed`, `edit_unconfirmed`, `expectation_not_observed` | The dispatch may have reached the application and the result is unknown | Read the record, field, or status. Reconcile the first attempt before another write. |
| `operation_in_progress` | A new visible LongRun or processing state followed dispatch | Call `get_operation_status` on the same tab with `after=operation.observation_id` and follow it to a terminal state. |
| `operation_failed`, `operation_completed`, `operation_completed_with_warning` | A new terminal status or error notification was observed after dispatch | Read the message in `operation.observations` and verify the effect on the expected record. |
| `saved` with `verification: "persisted_edits_observed"` | Save completed, and a reload of the same record showed every tracked edit | Continue. The reload already refreshed the page. |
| `save_unconfirmed` with `verification: "observed_save_completion"` | The UI showed Save completion and some edits still need verification | Read `unverified_edits` and the supplied hint. Use a fresh read of the exact record to confirm the values before another Save. |
| `save_value_mismatch` | Save completed, and the refreshed record differs from a verified edit | Compare the reported `differences` with the intended values. Check concurrency evidence before considering another edit. |
| `field_focus_unconfirmed`, `grid_focus_unconfirmed`, `action_focus_unconfirmed`, `choice_focus_unconfirmed`, `search_focus_unconfirmed`, `training_focus_unconfirmed` | The intended control did not receive or keep focus. With `not_applied` nothing was typed or clicked | Check the same scope again. Continue only after a new observation shows the intended control can receive input. With `unknown`, read the control first. |
| `edit_misdirected` | A different record key was observed after an edit | Verify the record and resolve the unexpected change before editing or saving. |
| `grid_edit_unconfirmed` | The cell commit was not observed. When the row is still resolved, `observed_value`, `row_index` and `row_id` show its current cell | Compare `observed_value` with the request before any retry. Inspect any visible editor or pending request in `diagnose_screen` before opening a dialog or issuing another command. Use the returned `row_id` for the next edit. |
| `grid_cell_unresolved` | The row or column did not match. A `row_id` from an earlier read no longer matches after any committed cell | Read the grid again and use the current `row_id`, or address the row by its business key. |
| `unsupported_grid_editor` | The cell editor is outside the supported input paths. `editor_closed` says whether the editor the tool opened was closed | If `editor_closed` is not `true`, inspect the grid with `read_visible` before another command. Use the named fallback or report the gap. |
| `grid_option_unresolved`, `field_option_unresolved` | The requested choice was not among the rendered options | Read the options with `read_visible` and pass an exact visible label. |
| `dialog_still_open`, `dialog_action_unconfirmed`, `dialog_reply_pending` | A dialog command has an unresolved outcome | Observe the same dialog, its validation, and the intended change. Check `pending_client_work` when present. A queued command can take effect later. The same dialog instance retains the pending reply across specialized and fallback calls. |
| `unverified`, `candidate`, `opened` (`find_screen`) | The menu listed items without a verifiable ScreenID, one unconfirmed entry, or the entry was clicked | Do not treat a candidate as the screen. Use `open=true` or `open_screen`, then verify with `inspect_screen`. |
| `settling: true`, `rows: null`, `empty_confirmed: false` | Grid or record data is provisional | Use a wait for the required grid rows or field value and read again. |
| `from_current_position`, `partial_grid_coverage`, `earlier_rows_unread`, `grid_start_unconfirmed` | The read began at the current window or could not prove the first window | Report the observed range. Use a scoped key search or a verified `start="first"` read before asserting that a record is absent. |
| `filter_operator_unavailable` | The column did not offer a unique matching condition | Use the returned choices. If `popup_closed` is false, inspect the active filter popup before using another tool. |
| `fallback` in an error | A specialized tool could not act | Use the named scoped fallback. For a click use `read_visible` and `press_control`. For text input use the applicable field or grid tool in fallback mode. |
| `read_only_tab` | The tab or the operator profile is read-only | Stop editing. Report the needed change to the user. |
| `contract_mismatch` | The MCP server and the backend publish different tools | Reconnect the MCP server (`/mcp` in Claude Code) or restart the agent, then retry. |
| `met`, `not_met` | A `wait_for` condition was reached, or the timeout ended | On `not_met`, read the `screen` summary and `observation_error` when supplied. Check the same scope before assuming a change happened. |
| `truncated: true` with `response_budget` | The result was cut to `max_bytes`. The summary keeps `state`, `outcome`, `code` and the reference when it fits. `reference_omitted: true` means the reference did not fit. `state: "response_truncated"` appears only for a result without a state | Act on the kept `state` and `outcome`. Narrow the target, lower the limit, or select fewer columns to see the rest. |
| `form: "blank"` | A keyed form shows no record | Use the rendered key lookup or record navigation, or call `new_record`. |
| `new_record_unavailable` | The settled form has no rendered Insert or New command | Read the screen's Help. A screen keyed by several fields can create a record through its key fields. Otherwise report the gap. |
| `screen_unavailable` | The site reports that the screen is unavailable, or the page did not finish loading | Check menu access and feature state with `diagnose_screen`. Report it instead of reopening the screen in a loop. |
| `search_unconfirmed` (`find_screen`) | The menu search text was not proven to reach the search box | Inspect the originating screen for unexpected text before another search or edit. Use `open_screen` when the ScreenID is known. |
| `help_topic_ambiguous` | Several Help headings match the topic | Repeat with one exact heading from the `sections` of `get_screen_help`. |
| `lookup_key_not_found`, `lookup_key_unconfirmed` | The selector search did not prove the key | Use `open_lookup` to see rendered keys, or the selector's own search. Check coverage before concluding absence. |
| `backend_unavailable`, `backend_timeout` with `not_applied` | The request failed before dispatch | Ask the user to run the backend start script if it is stopped. Once the connection returns, verify the original context and retry the call. |
| `backend_unavailable`, `backend_timeout`, `timeout` or `cancelled` with `unknown` | A dispatched call may have reached Acumatica | After reconnecting, read the original record and operation status. Use Trace if needed. Retry a changing operation only when the evidence establishes that it did not take effect. |
| `invalid_config` | The facade cannot read the local configuration | Report the message as given. In a workspace the install creates `web-proxy/.local/config.json`. If it is missing, ask the user to rerun the installer or the start script. Do not invent a file name, a path, or a format. |

Chrome needs no manual step. The backend opens or reuses its managed Chrome when `open_site` or `list_sites` runs. Ask the user to open a tab only when the tools report a Chrome confirmation prompt or a manual sign-in.

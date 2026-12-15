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
| `validation_failed` | Acumatica reported a field or form error | Read `validation`. Fix the value or report it. Do not save. |
| `ambiguous_control`, `ambiguous_lookup_key` | Several controls or rows match | Narrow with `view`, `container`, an exact technical name, or another key part. |
| `control_unavailable` | The control is missing, disabled, or covered | Check `obstruction` and `availability` when supplied. Read the same scope with `read_visible` or `diagnose_screen`. |
| `popup_close_unconfirmed` | A popup dismissal was dispatched without a verified close | Reread overlays in the same scope before attempting another command. |
| `action_not_supported`, `action_restricted` | The tool or operator policy does not allow it | Stop and report. Do not use another channel. |
| `record_context_changed`, `screen_changed` | The record, company, branch, or screen differs from the reference | Inspect again and confirm the intended record. |
| `record_settling`, `record_settling: true` | A keyed screen is visible while its record or draft is still unresolved | Keep the tab. Wait for the intended key or open a draft when the screen is ready. Inspect again before writing. |
| `record_opened`, `record_navigation_unconfirmed` | Key entry or a lookup opened a verified record, or its destination is still unproven | Use the returned `record_ref` once available. Inspect the same tab before starting another write. |
| `action_dispatched`, `action_unconfirmed`, `save_unconfirmed`, `edit_unconfirmed`, `expectation_not_observed` | The dispatch may have reached the application and the result is unknown | Read the record, field, or status. Reconcile the first attempt before another write. |
| `field_focus_unconfirmed` | The verified editor did not retain focus before text input | Inspect the same record and editor, then obtain a fresh reference for another attempt. |
| `edit_misdirected` | A different record key was observed after an edit | Verify the record and resolve the unexpected change before editing or saving. |
| `grid_edit_unconfirmed`, `grid_editor_left_open` | The value or the end of grid editing needs verification | Read the exact row. Inspect any visible editor or pending request in `diagnose_screen` before opening a dialog or issuing another command. |
| `dialog_still_open`, `dialog_action_unconfirmed`, `dialog_reply_pending` | A dialog command has an unresolved outcome | Observe the same dialog, its validation, and the intended change. Check `pending_client_work` when present. A queued command can take effect later. The same dialog instance retains the pending reply across specialized and fallback calls. |
| `unverified`, `candidate`, `opened` (`find_screen`) | The menu listed items without a verifiable ScreenID, one unconfirmed entry, or the entry was clicked | Do not treat a candidate as the screen. Use `open=true` or `open_screen`, then verify with `inspect_screen`. |
| `settling: true`, `rows: null`, `empty_confirmed: false` | Grid or record data is provisional | Use a wait for the required grid rows or field value and read again. |
| `filter_operator_unavailable` | The column did not offer a unique matching condition | Use the returned choices. If `popup_closed` is false, inspect the active filter popup before using another tool. |
| `fallback` in an error | A specialized tool could not act | Use the named scoped fallback. For a click use `read_visible` and `press_control`. For text input use the applicable field or grid tool in fallback mode. |
| `read_only_tab` | The tab or the operator profile is read-only | Stop editing. Report the needed change to the user. |
| `contract_mismatch` | The MCP server and the backend publish different tools | Reconnect the MCP server (`/mcp` in Claude Code) or restart the agent, then retry. |
| `met`, `not_met` | A `wait_for` condition was reached, or the timeout ended | On `not_met`, read the `screen` summary. Do not assume the change happened. |
| `truncated` with `response_budget` | The result was cut to `max_bytes` | Narrow the target, lower the limit, or select fewer columns. |
| `form: "blank"` | A keyed form shows no record | Use the rendered key lookup or record navigation, or call `new_record`. |
| `lookup_key_not_found`, `lookup_key_unconfirmed` | The selector search did not prove the key | Use `open_lookup` to see rendered keys, or the selector's own search. Check coverage before concluding absence. |
| `backend_unavailable`, `backend_timeout` with `not_applied` | The request failed before dispatch | Ask the user to run the backend start script if it is stopped. Once the connection returns, verify the original context and retry the call. |
| `backend_unavailable`, `backend_timeout`, `timeout` or `cancelled` with `unknown` | A dispatched call may have reached Acumatica | After reconnecting, read the original record and operation status. Use Trace if needed. Retry a changing operation only when the evidence establishes that it did not take effect. |
| `invalid_config` | The facade cannot read the local configuration | Report the message as given. In a workspace the install creates `web-proxy/.local/config.json`. If it is missing, ask the user to rerun the installer or the start script. Do not invent a file name, a path, or a format. |

Chrome needs no manual step. The backend opens or reuses its managed Chrome when `open_site` or `list_sites` runs. Ask the user to open a tab only when the tools report a Chrome confirmation prompt or a manual sign-in.

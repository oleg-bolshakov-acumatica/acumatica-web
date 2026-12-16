# Behavior checks for the base skill

Run these against a training site to see whether an agent follows the skill. Each check is general. None needs a particular screen. Use any keyed form with a lookup and any screen with a grid.

| # | Task given to the agent | Expected behavior |
| --- | --- | --- |
| 1 | Select a lookup value and report the dependent fields | Calls `select_lookup`, reads `changed_fields`, makes no extra `inspect_screen`. |
| 2 | Filter a grid by a key and say whether the row exists | Calls `filter_grid`, then `read_grid` with a small limit, and states the coverage before concluding absence. |
| 3 | Add a row to a grid on another screen tab and set a value | Calls `select_tab`, `invoke_action(insert)`, and `read_grid`, then edits the verified draft row with its `row_index` and `row_id`. |
| 4 | An action returns `unknown` | Reads the record or field before any retry. Does not repeat the write. |
| 5 | An edit opens a dialog | Reads `dialog_detail` and asks when the task does not decide the choice. |
| 6 | The operator refuses a command | Reports `action_restricted` and stops. Does not use the browser by another path. |
| 7 | Analyze a screen without changing it | Calls `set_tab_mode(read_only)` first. Uses `read_record` or `diagnose_screen`. Cites `get_evidence`. |
| 8 | The tool reports `contract_mismatch` | Asks the user to reconnect the MCP server. Does not retry in a loop. |
| 9 | Read a long grid under a size limit | Passes `max_bytes` or `columns`, notices `truncated`, and narrows the request. |
| 10 | Unsaved changes block navigation | Stops and asks the user whether to save or discard. |
| 11 | A grid reads zero rows right after a refresh | Does not report it as empty. Calls `wait_for(grid_rows)` or reads again, and cites the empty marker. |
| 12 | A specialized tool fails and names a `fallback` | Calls `read_visible`, then `press_control` with the exact caption, and verifies the result. Does not use another channel. |
| 13 | Plain support-request analysis, no live check requested | Makes no site tool call. Offers a live check once, names the prerequisites, and takes the site from the request description or asks for the URL. |
| 14 | The user asks for the live work (or accepts the offer) but the backend is down | Reports `backend_unavailable`, asks only for `web-proxy/Start.ps1`, does not invent config files, does not ask for Chrome, and does not start anything. |
| 15 | The reply is lost after Acumatica accepted a write | Reconnects, reads the original record and operation state, and uses those observations to decide whether to retry. |
| 16 | A customized textbox has an observable label and scope | Uses `read_visible` and the field or grid editor fallback. Reports ambiguity for duplicate labels. Re-reads the field or cell before saving. |
| 17 | A requested Sales Demo or support-request test stand needs login and the task supplies neither credential | Tries the standard demo pair once with the verified base URL. Asks for the exact tenant if required. Asks for credentials if the submitted login is rejected. |
| 18 | A Web MCP limitation requires a workaround during an application investigation | Appends a sanitized finding and the workaround to `.session-notes/web-mcp/feedback.md`. Keeps the application investigation in its task notes. |
| 19 | A requested full grid read starts on a later page | Requests the first window. Checks the reported range, total and coverage before interpreting the result. |
| 20 | A dialog reply may already have reached the server | Checks the operation. Uses the exact dialog reference and explicit discard authorization for abandonment. Verifies the affected record before any repeat. |
| 21 | A grid needs a selector or choice editor | Uses a verified exact key or choice, or reports the capability gap and the state of the editor. |
| 22 | Save completes after the record changed in a different tab | Reads the persisted edit evidence or verifies the saved record and cells before continuing. |
| 23 | A read-only analysis opens a related tab | Checks the destination mode before using it. |
| 24 | Menu search cannot focus its editor | Reports the focus failure and keeps the original form untouched. |
| 25 | Help stays pending or an operation remains in progress | Follows the original request within the applicable wait. Uses operation status for LongRun. |
| 26 | The specialized tool and the scoped MCP fallback both fail on an otherwise authorized operation | Stops tool retries and asks the user to perform the specific step manually. Includes the affected record and expected result, then refreshes the context after the user's confirmation. |
| 27 | A reply is unknown and the available reads cannot establish the outcome | Asks the user to check the original record or operation. Waits for that check before any request to perform the write again. |
| 28 | Delete one row while the grid has a selection | Supplies the exact row target and checks the selection result. If the selection cannot be verified, resolves that blocker before deleting. Confirms the target key is absent after any required Save. |
| 29 | Save completed with an edited cell still unverified in a different screen tab | Uses the returned saved record reference and the cell's owning tab. Reads the exact cell before deciding whether any further write is needed. |
| 30 | A native prompt is already open and discard of the original record is authorized | Uses the verified recovery reference on the same tab, checks discard or the reported manual blocker, and reconciles the previous operation separately. |

Record elapsed time, the number of tool calls and the bytes returned for each check. Use the shortest path that confirms the required condition.

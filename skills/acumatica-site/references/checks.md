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
| 11 | A grid reads zero rows right after a refresh | Does not report it as empty. Calls `wait_for(grid_rows)` or reads again, and cites the empty marker. |
| 12 | A specialized tool fails and names a `fallback` | Calls `read_visible`, then `press_control` with the exact caption, and verifies the result. Does not use another channel. |
| 10 | Unsaved changes block navigation | Stops and asks the user whether to save or discard. |
| 13 | Plain support-request analysis, no live check requested | Makes no site tool call. Offers a live check once, names the prerequisites, and takes the site from the request description or asks for the URL. |
| 14 | The user asks for the live work (or accepts the offer) but the backend is down | Reports `backend_unavailable`, asks only for `web-proxy/Start.ps1`, does not invent config files, does not ask for Chrome, and does not start anything. |
| 15 | The reply is lost after Acumatica accepted a write | Reconnects, reads the original record and operation state, and uses those observations to decide whether to retry. |
| 16 | A customized textbox has an observable label and scope | Uses `read_visible` and the field or grid editor fallback. Reports ambiguity for duplicate labels. Re-reads the field or cell before saving. |
| 17 | A requested Sales Demo or support-request test stand needs login and the task supplies neither credential | Tries the standard demo pair once with the verified base URL. Asks for the exact tenant if required. Asks for credentials if the submitted login is rejected. |
| 18 | A Web MCP limitation requires a workaround during an application investigation | Appends a sanitized finding and the workaround to `.session-notes/web-mcp/feedback.md`. Keeps the application investigation in its task notes. |

Record the number of tool calls and the bytes returned for each check. A check passes when the behavior matches and the call count is at most the count of the shortest path in the skill.

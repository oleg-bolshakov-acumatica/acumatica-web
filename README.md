# Acumatica Site MCP

A general toolkit for working in a live Acumatica site: an MCP server and base skills for Modern UI. It contains no business scenario. Business examples such as project billing are acceptance examples only. See the [concept](docs/strategy/concept.md) for the layers and rules, and the [backlog](docs/strategy/backlog.md) for open findings and ideas.

Acumatica Site MCP connects local Codex and Claude Code sessions to Chrome on Windows. The backend owns Chrome, tab state, version caching, and Modern UI actions. The stdio facade exposes the same tool definitions to both clients.

## Local setup

Use Python 3.11+ and installed Chrome. To start the backend in its own elevated window, right-click `Start-Backend.ps1` in File Explorer and choose **Run with PowerShell**. Approve the Windows elevation prompt if it appears. The launcher creates the default local configuration and token on first use and retains existing files. The window stays open and closing it stops the backend.

For manual setup, run the following from the project root in PowerShell.

```powershell
New-Item -ItemType Directory -Force .local
Copy-Item examples/backend.config.json .local/config.json
python -c "from pathlib import Path; import secrets; Path('.local/backend.token').open('x', encoding='ascii').write(secrets.token_urlsafe(32))"
```

Give the backend and facade accounts read access to the settings and token. Limit other accounts' access using Windows file permissions. Paths in the JSON file are resolved relative to that file. Keep the token and local configuration with the deployment. Set `chrome_executable` if Chrome lives outside the usual install directories. The example uses its own `.local/chrome` profile for managed launch.

Start the backend from an interactive terminal under the selected account.

```powershell
python -m acumatica_proxy --config .local/config.json
```

Call `open_site` to launch or reuse visible Chrome with the dedicated managed profile. The backend uses the profile's local CDP port and shares the browser connection across agent sessions. Keep that Chrome profile to reuse its Acumatica session while it remains valid. Acumatica can still request sign-in, SSO, or MFA. [Chrome remote debugging](https://developer.chrome.com/blog/remote-debugging-port)

On a cold launch, the backend disables Chrome's offers to save passwords and the Autofill features for addresses and payment cards in the dedicated managed profile. Set `allow_chrome_save_prompts` to `true` to manage these settings in Chrome. The first page or control in a cold session can take longer. For a provisional site or screen result, keep its tab ID and check the same target as it loads. See [cold loads and readiness](skills/acumatica-site/references/operations.md#cold-loads-and-readiness).

Pass the current Acumatica address to `open_site(url)`. The optional `site_base_urls` list supplies discovery hints for recognizing tabs whose URLs do not expose a standard Acumatica route. An empty list keeps standard route detection available. The list neither opens those sites at startup nor limits which URL the tool can accept. Training profiles bind their credentials to the configured site separately.

To reuse a regular Chrome tab, opt in with `discover_standard_chrome: true` or add its data directory to `chrome_data_dirs`. Enable remote debugging in `chrome://inspect/#remote-debugging`, call `list_sites`, and allow the new connection in Chrome. After a denied, timed-out, or cancelled attempt, call `list_sites` with `retry_chrome: true` when you are ready to respond to the browser. An existing approved connection is reused. Set `discover_standard_chrome: false` and leave `chrome_data_dirs` empty to use only the managed profile. [Connecting to a running Chrome](https://developer.chrome.com/blog/chrome-devtools-mcp-debug-your-browser-session)

## Copy to a consuming workspace

1. Copy `acumatica_contract/`, `acumatica_mcp/`, and `acumatica_proxy/`, including the JavaScript files under `acumatica_proxy/dom/`, into a directory of your choice. Include `Start-Backend.ps1` and `examples/` to use the Windows launcher. Include `scripts/` to use the smoke checks.
2. Set up the backend config and token in the intended environment. Set the same port and token path in the facade's config. The facade uses the local transport settings. Chrome paths and site base URLs are backend settings.
3. Merge the entry in `examples/codex.config.toml` into the target Codex project's `.codex/config.toml`. For Claude Code, merge `examples/claude.mcp.json` into `.mcp.json` and the approval settings in `.claude/settings.json` into the project's settings. Replace the placeholder paths and trust the workspace through the client. The project approval applies to `acumatica-site-mcp`. [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) · [Claude Code MCP permissions](https://code.claude.com/docs/en/permissions#mcp) · [Claude Code workspace trust](https://code.claude.com/docs/en/mcp#project-server-approvals-and-workspace-trust)
4. Start the backend independently. Check discovery in the agent, then invoke `list_sites`. Call `open_site` with the Acumatica login URL and use the returned `tab_id` for `get_site_info`. Set `refresh` to true to refresh the version cache.

## Delivery to engineering workspaces

`deploy/Install-Workspace.ps1 -Workspace <path> -Client claude|codex [-Standalone | -SharedBackendConfig <path>] [-BackendPort <port>] [-Update] [-ApplyDocs] [-WhatIf] [-Force]` installs the facade, backend, and base skill. Commit the standalone `web-proxy/.local/config.json` with the port and relative file paths. The first start from a clean clone creates the ignored local token. Use `-Standalone` to remove a previously configured shared connection and `-BackendPort` to set the standalone port. For a shared backend, use `-SharedBackendConfig` in each workspace on the same drive. The installer stores a relative reference in an ignored descriptor. The backend and facade accounts need read access to the shared configuration and its token. The operator starts the backend from its owning installation. Use `deploy/Check-Delivery.ps1 -Workspace <path>` for file and discovery checks, then run `web-mcp/scripts/Check-WebMcp.ps1 -Invoke` from each installed workspace to verify authenticated calls. [Workspace delivery](docs/delivery/workspace-delivery-plan.md)

## Checks

```powershell
python -m unittest discover
python -m scripts.check_mcp backend --config .local/config.json
python -m scripts.check_mcp facade --config .local/config.json
python -m scripts.check_mcp facade --config .local/config.json --invoke
```

Facade discovery works before backend setup. The invocation check requires a running backend and reports Chrome connection states separately from the recognized sites. If the backend is unreachable, check its interactive terminal, the configured port, and workspace loopback access. Verify the token when either process reports an authentication error. When a tab reference becomes stale, call `list_sites` again. A timeout after opening a tab can have an unknown outcome. Check the inventory before retrying.

An application build obtained from About carries `source: "about"`. An unavailable database version has a null value and an explicit reason.

Use `get_site_info(source="about")` to check the build shown by the site. `get_operation_status` reads visible LongRun and processing results and accepts a previous `observation_id` as `after` for a short `wait_ms`. Use `read_trace` from the form that initiated the operation and choose another `request_index` when the results identify a more relevant request.

Use `inspect_shell` to read Business Date and the current company and branch. Use `target="business_date"` to verify an ambiguous localized date in the calendar, `target="organization"` for the visible company and branch tree, and `target="settings"` for the Settings menu. `inspect_shell(target="link")` reads the same-site link from Get Link. Pass the inspected shell `ref` as `shell_ref` to `set_business_date` or `select_organization`. Both changes require a clean screen and invalidate earlier references. Reinspect the screen and its parameters afterwards.

Proxy requests appear in the `Start-Backend.ps1` window by default. Set `request_log` to `debug` for timings and result sizes or `off` for a quiet console. The log shows request IDs, tool names, outcomes, and durations.

## Training sign-in and Modern UI

Configure `training_profiles` in the backend settings when the agent needs to sign in. Each profile has a `base_url`, `username`, and local `password_file`. Set `tenant` in the profile or pass it explicitly to `sign_in_demo`. A tenant fixed by the profile governs whether a supplied tenant is accepted. Single-tenant forms can omit the selector. Set `default_training_profile` to the intended profile. The backend account reads the password files. Call-level sign-in requires `username`, `password`, and `expected_base_url` together. Supply the intended test site's base URL including its virtual directory. Set `inline_credentials` to `false` to disable call-level sign-in.

On a requested demo or support-request test site, the skill can try the standard Sales Demo login once when credentials are absent. If the site requires a tenant, the tool returns a tenant-selection state before entering credentials. Record toolkit issues and workarounds in the local workspace's `.session-notes/web-mcp/feedback.md`. [Sign-in procedure](skills/acumatica-site/references/sign-in.md) · [Feedback journal](skills/acumatica-site/references/feedback.md)

Once signed in, call `open_screen` and `inspect_screen`. Use the returned field and grid references for lookup, filtering, and edits. Use `new_record` for a new card and `open_lookup` to see its rendered selector keys. Call `select_lookup` with an exact key to use the rendered row or the selector's Search box. For a grid, use `filter_grid` for quick search or a column condition, then verify the exact business key in the resulting rows. Call `save_record` with the current record reference when the changes are ready to persist. Set `refresh=true` on `open_screen` to reload the current screen and verify the persisted result. The record key of a form with record navigation is discovered from the rendered form: the leading header fields that end with a selector. Set `record_keys` to override it for a ScreenID using visible technical field names, for example `{"XX000000": ["View.KeyField"]}`.

Use backend `new_record_symbols` with the visible new-number symbols used by the site. Its default is `["<NEW>"]`. For localized column condition captions, add their exact text under the corresponding operator in `filter_operator_labels`, for example `{"greater_than": ["Est supérieur à"]}`. The backend still resolves the available options in the owning popup. [Example backend configuration](examples/backend.config.json)

Mutating tools return changed fields, validation messages, and a compact screen summary. Use `inspect_screen` with a `target` for details. Build field and grid references from the complete shared `ref` plus the technical name. Add `view` or `container` to separate duplicates. For `invoke_action` and `press_control` pass the current `record_ref` for a keyed record or the observed `ref` as `screen_ref` for an unkeyed screen. An edit that opens a dialog returns `dialog_open` and the message and buttons under `dialog_detail`. Answer through `invoke_action(scope="dialog")`.

`invoke_action` dispatches any command found in the rendered toolbar by technical name or exact caption. By default every command is allowed (`action_policy.profile` is `full`). The profile `edit` refuses commands that release, process in bulk, delete, or void (`release`, `process`, `delete`, `void`, `reverse`, and their `All` variants) unless listed in `action_policy.allow`. Use `action_policy.deny` to block further commands in any profile. Both take command names or captions. Restart the backend after changing the policy.

`action_policy.profile` selects a base level: `read_only` (no edit, save, or changing command on any tab), `edit` (restricted commands refused), `edit_and_process` (also allows `release` and `process`, still refuses `delete` and `void`), or `full` (the default, everything the site offers). `allow` and `deny` refine it. An agent can additionally call `set_tab_mode(tab_id, "read_only")` for one tab. That restriction cannot be lifted through the tools.

Check `action_policy_profile` and `tab_mode` in discovery or screen diagnostics for the effective settings.

Read results are compact by default. `open_screen` and `new_record` return a summary with a shared `ref`, and a control reference is that `ref` plus the control's name. Pass `detail="full"` for the whole snapshot. Read tools accept `max_bytes`. If the facade and backend publish different tools after an update, calls return `contract_mismatch`: reconnect the MCP server (for example `/mcp` in Claude Code).

Use `inspect_screen` with `target={"kind":"fields","name":"CustomerID"}` for a targeted field read, or request `tabs`, `grids`, or `actions`. A focused field result includes the detected `editor_kind`. Use `select_tab` with the expected ScreenID and a technical `tab_name` or exact caption. Supply the returned tab bar container when multiple bars have a matching caption.

Use `find_screen` for menu discovery. Menu aliases can lead to a different navigation ScreenID. Read the resulting form with `open_screen` when navigation is requested. Use `invoke_action` for supported commands and `set_grid_cell` for a text, numeric, or date cell on an exact rendered business row.

Use the failure's `fallback` when provided. `read_visible` and `press_control` cover visible controls. For a text editor with an exact observed label and role `textbox`, set `visible_editor=true` on `set_field`. For a grid textbox, set `editor_role="textbox"` on `set_grid_cell`. When a row has no key, use its `index` and `row_id` from a current `read_grid` call. If a list uses a different technical name for a key column, configure `grid_key_aliases` by destination ScreenID, column name, and form key field. `open_record` verifies every key component. [Standard controls](skills/acumatica-site/references/controls.md)

Use `get_screen_help` from the form being investigated. It opens contextual Help and returns a short excerpt and section titles when the inline view is available. Pass an exact `topic` to read or open that section. When Help opens a separate documentation page, the tool returns a verified link. Use `close=true` to dismiss inline Help.

`scripts/project_smoke.py` is an acceptance example that creates a project from a template and verifies it after refresh. It is not part of the toolkit and shows how the general tools combine in one scenario. Run it against the intended QA instance and supply `--tenant` when applicable. [Modern UI source notes](docs/implementation/modern-ui.md) · [Verification evidence](docs/implementation/development-evidence.md)

Set `include_metrics` in the backend config to collect CDP call counts, stage-specific backend waits, and result sizes. The load, lookup, and Save metrics identify where the backend waited for observable UI evidence. Use `python -m scripts.benchmark --tab-id <tab-id>` for the warm read path and add `--grid <technical-name>` for the 50-row sample.

## Next development phase

The [evolution strategy](docs/strategy/README.md) defines the next MCP capabilities, the accompanying Acumatica interaction skills, and the order for validating them on the demo site and in both consuming clients.

The [Acumatica Site skill](skills/acumatica-site/SKILL.md) is maintained in this checkout. Copy its folder and references to the consuming workspace's skill location when deploying it.

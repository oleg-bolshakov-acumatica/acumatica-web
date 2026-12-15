# Acumatica Browser MCP

Build the local Chrome integration defined in [acumatica-mcp-plan.md](acumatica-mcp-plan.md) for Acumatica engineering workspaces such as `codex-acwl` and `claude-acwl`. Codex and Claude Code use the same tools, schemas, and result semantics. Use Project Accounting, Construction, and Construction Project Management scenarios as acceptance examples that validate the shared Modern UI adapter. The toolkit itself stays general: see [the concept](docs/strategy/concept.md).

Write all new Markdown files and code comments in English. Use the product source and Selenium tests from the engineering workspace as reference material. Confirm runtime selectors and behavior in Chrome on the target Acumatica build.

## Scope of the Toolkit

The MCP server and the base skills implement general Acumatica and Modern UI concepts only: sign-in, navigation, forms and fields, lookups, grids, screen tabs, toolbar and dialog commands, long-running operations, Trace, Help, and the feature-enablement screen. They contain no business scenario, no ScreenID-specific logic, and no field names of a particular form. This is an Acumatica-specific service, not a Project Accounting or billing service. [Concept](docs/strategy/concept.md) defines the layers and the decision rules. [Backlog](docs/strategy/backlog.md) tracks open findings and abstraction candidates.

- Record keys come from operator settings (`record_keys`) or from the rendered form. Which commands an agent may run is operator policy (`action_policy`), not a per-screen list in code.
- Scenarios such as creating and billing a project are acceptance examples that exercise the toolkit. Applied skills for a scenario or for support-request analysis are built on top of the base skill in a separate layer and are outside this project.
- Tests, fixtures, and documents may use concrete screens. Code under `acumatica_proxy/`, `acumatica_contract/`, `acumatica_mcp/`, and `skills/acumatica-site/` may not.
- When a scenario needs something the tools cannot do, add or generalize a concept (for example dialog replies or an action policy) rather than a scenario-specific command.

## Runtime and Process Boundaries

`Codex or Claude Code → MCP stdio facade → loopback HTTP → Acumatica backend → Chrome CDP`

- Support Windows first with Python 3.11+, the Python standard library, and installed Google Chrome. Ship the DOM helpers as JavaScript source executed inside Chrome. Runtime startup requires no package installation.
- Run the backend independently under an operator-selected Windows account with access to the configured Chrome data directories and Acumatica site. It can outlive agent sessions and serve both clients. Run visible Chrome and complete browser prompts in an accessible interactive Windows session. Windows service deployment is an open decision.
- Let the agent launch the stdio facade in its normal sandbox. The facade owns MCP lifecycle, tool discovery, schema validation, cancellation, and request forwarding. Use newline-delimited UTF-8 JSON-RPC on stdio and write diagnostics to stderr. Keep `tools/list` available while the backend is offline or Chrome is awaiting confirmation. Tool calls recover after the backend becomes reachable without restarting the agent.
- Use a configurable endpoint bound to `127.0.0.1`. Provide a versioned backend HTTP contract with `GET /health`, `GET /status`, and `POST /invoke`. Authenticate the facade to the backend and validate the operation and arguments at the backend boundary. Keep endpoint credentials in local configuration with appropriate access permissions. Expose only the Acumatica operations defined below.
- Keep Chrome discovery, launch, CDP, tab state, the version cache, and training profiles in the backend. Serialize state-changing operations against the same tab, including calls from different clients. Report backend availability, Chrome connection state, and the Acumatica tab list separately.
- Before building browser features, verify loopback access from each actual agent sandbox and test backend startup under an account distinct from the facade's account. Diagnose access failures in the applicable workspace configuration and keep its sandbox in place. Record the MCP revisions requested by the installed Codex and Claude Code builds and implement the modes those clients need behind the common tool contract.

Use the following planned entry points from the project root.

| Command | Purpose |
| --- | --- |
| `python -m acumatica_proxy` | Start the standalone backend in the selected Windows account. |
| `python -m acumatica_mcp` | Run the stdio facade. Register this entry point in the agent's project configuration. |
| `python -m unittest discover` | Run local tests with the standard library. |

Provide project-scoped `.codex/config.toml` and `.mcp.json` examples for the facade. Set the working directory or package path explicitly so the facade can start from a consuming workspace. The SQL integration in the engineering workspaces (`db-proxy` / `db-mcp`) is the reference for process lifetime, health checks, and recovery. Keep the browser integration separate from the workspace's existing SQL and corporate MCP tools.

## Chrome and Site Discovery

- Connect lazily on the first `list_sites` or `open_site`. Discover the managed Chrome profile through `DevToolsActivePort`. Allow opt-in discovery of standard and explicitly configured data directories. Use `Target.getTargets` on the browser WebSocket and attach to candidate tabs only. Surface Chrome's consent prompt as a connection state. After a declined, timed-out, or cancelled confirmation, wait for `list_sites(retry_chrome=true)` before retrying the same unmanaged endpoint.
- Open a new tab in the managed Chrome profile or reuse an already connected browser. Launch visible managed Chrome with a dedicated persistent data directory and `--remote-debugging-port=0` when needed. Disable password-saving offers and address and payment-card Autofill by default in the dedicated profile on cold launch. Prefer the managed connection and start new unmanaged connections through opt-in discovery. Allow an explicit Chrome executable and profile path. Bound launch and connection waits.
- Implement the local CDP WebSocket over `asyncio` with HTTP Upgrade validation, client frame masking, fragmentation, ping/pong, close handling, and bounded timeouts and message sizes. Match responses by `id` and route events by `sessionId`. On disconnect, resolve pending calls with an explicit error and refresh the tab inventory on reconnect. Retry reads after reconnect when appropriate. Inspect the screen state before retrying an interrupted action.
- Track browser instance, tab ID, and Acumatica base URL. Use configured addresses and URL markers first, then a short DOM check limited to candidates. Preserve the scheme, host, port, and Acumatica virtual directory when deriving a base URL. Never take the site origin from a return parameter. Return the visible login state, `ScreenID`, tenant, company, and branch when available.
- For a confirmed base URL, issue one in-browser `GET <base>/entity` from the same site with `Accept: application/json` and `credentials: "omit"`. Read `version.acumaticaBuildVersion` and `version.databaseVersion` separately. The latter is the Acumatica database version. Cache by base URL and return source and check time. Allow a forced refresh. When the request is unavailable, use `Settings → About` if accessible and report the database version as unknown with a reason.

### Initial Verification Target

Use the supplied QA URL for anonymous checks.

| Item | Expected value |
| --- | --- |
| Login URL | `http://bel-hyp-qa-065.int.adds.acumatica.com:30257/Frames/Login.aspx?ReturnUrl=%2f` |
| Base URL | `http://bel-hyp-qa-065.int.adds.acumatica.com:30257/` |
| Version endpoint | `http://bel-hyp-qa-065.int.adds.acumatica.com:30257/entity` |

Include this address and a virtual-directory variant in normalization tests. The login page and anonymous version endpoint have responded to direct HTTP checks. Confirm the same slice through Chrome from each workspace. Record the chosen training tenant, standard form, Generic Inquiry, and customized screen before running the acceptance scenario. `PM301000` is a candidate for the standard form in the acceptance scenario only, subject to availability on the selected build and tenant. No product code depends on it.

## Sign-In and Modern UI Actions

- Run `sign_in_demo` only on an explicit call and after matching the configured training URL and login form. Match the tenant when configured or when the site requires a choice. On single-tenant installations the tenant selector can be absent. Use the operator's configured default training profile when the caller omits its name. For typical training deployments, configure an `admin` login with the locally supplied training password. Keep the documented `u100` profile available for installations using that dataset. Keep profile passwords in backend-local configuration and supply credentials only to the verified Chrome form. The base skill can use the standard Sales Demo credential pair once on an intended demo or support-request test site when the task supplies neither value. For call-level login, supply `username`, `password`, and the intended test site as `expected_base_url` together. The backend compares this address with the tab and login form before input. The operator can disable call-level login with `inline_credentials: false`. Keep credentials and session data out of MCP results, logs, and fixtures. Use existing browser sessions and return an actionable waiting state for SSO, MFA, or mandatory password changes. Treat first-time administrator setup as a separate manual workflow.
- Capture sanitized rendered DOM fixtures for the shell, a standard entry form, a Generic Inquiry, and a customized screen. Include fields, sections, separate form and grid toolbars, `More` actions, grids, lookups, and dialogs. Record which identifiers are present in the rendered DOM and which are known only from source templates.
- Build a compact screen snapshot in one DOM pass. Include `ScreenID`, visible context, the active section or dialog, fields, grids, and available actions. Scope control lookup to the active dialog or section and use technical names within the relevant view and container. Use role and label as fallback identifiers and return candidates when ambiguous. Resolve controls again after navigation or rerendering.
- For each baseline interaction, implement and verify a standard path and a fallback using more general scoped inspection and visible UI controls. Both paths must verify the same target and observable result. Use the [Modern UI control groups](docs/strategy/modern-ui-controls.md) to plan this coverage.
- Support screen navigation by `ScreenID`, entry forms substituted by lists or Generic Inquiries, grid filters, record selection by business key, field entry, and lookup selection. Account for localization and user permissions. Report whether grid results cover visible rows, one page, or the requested range. Bound the row count and response size.
- Treat the first load after Chrome startup, sign-in, or opening a new control as potentially cold. Prefer the existing tab and check the next required control, key, or grid rather than assuming a ready shell has loaded the data. Use the selector's own search or scoped column filter and the target grid's quick search or column filter. Check the exact business key and the observed coverage before acting. Follow the [Acumatica Site skill](skills/acumatica-site/SKILL.md) for user workflows.
- Send user-level input through Chrome. Wait for observable outcomes such as updated dependent fields, refreshed grid rows, a dialog, or validation errors. Return the changed fields and form state. Surface unsaved changes for user resolution. Make saving a separate call that verifies the expected site, tenant, screen, and record key, plus company and branch when relevant. Perform the first save on the configured training tenant and verify it by rereading after refresh. By default the agent may run every command the site offers to the signed-in user (`action_policy.profile` is `full`). The operator can restrict this with the profiles `read_only`, `edit`, or `edit_and_process` and with `allow` and `deny` lists. The restricted set (release, process, delete, void, reverse) stays available as a capability.

## Tool Contract

Keep tool names, argument schemas, and structured results identical across clients. Report actionable states for unavailable dependencies, manual sign-in, stale tab references, ambiguous controls, and validation failures. Report an interrupted write as having an unknown outcome when the resulting state cannot be verified.

| Tool | Expected result |
| --- | --- |
| `list_sites(retry_chrome=false)` | Chrome connection states and available Acumatica tabs with `tab_id`, base URL, screen, login state, and cached versions when available. Set `retry_chrome` for an intentional retry after an unsuccessful Chrome confirmation. |
| `open_site(url)` | New tab, its `tab_id`, detected base URL, and loading or login state. |
| `get_site_info(tab_id, refresh=false, source optional)` | Application build and database version with independent source and check time. `source="about"` reads the displayed application build. |
| `sign_in_demo(tab_id, profile optional, tenant optional, username optional, password optional, expected_base_url optional)` | Training sign-in with a configured profile, or with a username, password and expected base URL supplied together. The verified site and any requested tenant must match. When a tenant is required before login, return its bounded visible choices when available. |
| `find_screen(tab_id, screen_id or query, open optional)` | Search box lookup by ScreenID or by screen caption. Returns the verified identity or the visible menu candidates. With `open=true` the single exact caption match is clicked and its ScreenID returned as `opened_screen_id`. |
| `get_screen_help(tab_id, topic optional, wait_ms optional, close optional)` | Open contextual Help for the active screen and read its sections. Select an exact heading or topic, or dismiss inline Help. |
| `open_screen(tab_id, screen_id, refresh=false, discard_changes optional, record_ref optional, abandon_dialog_ref optional)` | Navigation outcome and resulting screen state. Discard requires an explicit reload of the current screen and its verified record or draft reference. An explicit dialog reference authorizes leaving a stuck dialog while preserving the previous operation's uncertainty. |
| `inspect_screen(tab_id, target optional)` | Snapshot of the form, visible context, and control references. A target restricts the result to fields, grids, actions, or screen tabs and can specify an exact name, view, or container. |
| `select_tab(tab_id, screen_id, tab_name, container optional)` | Selection of a screen tab by exact technical ID or caption with verified active state, including available tab overflow. |
| `invoke_action(tab_id, screen_id, command, scope optional, container optional, record_ref optional, screen_ref optional, expect optional)` | Dispatch a rendered command or reply to the active dialog. Use the observed record reference or shared screen reference. `expect` confirms a newly observed value for the same field and context. |
| `get_operation_status(tab_id, after optional, wait_ms optional)` | Visible LongRun or processing state, with a bounded wait for an observation to change. |
| `read_trace(tab_id, limit optional, severity optional, include_stack optional, request_index optional)` | Bounded messages in the source screen's Trace view, with request scope and correlation evidence. |
| `read_grid(tab_id, grid_ref, limit, columns optional, details optional, start optional)` | Bounded rows with current filter and actual coverage. The default uses the current window. Use `start="first"` to request the verified first window. Include the observed `dialog_ref` for a dialog grid. |
| `set_grid_cell(tab_id, grid_ref, key or row_index and row_id, column, value, editor_role optional)` | Edit a supported cell on a row addressed by its business key or observed index and rendered identity. Pass a boolean for a checkbox and the observed `dialog_ref` for a dialog grid. Use `editor_role="textbox"` for the scoped text fallback. Return the committed UI value and changed cells. |
| `filter_grid(tab_id, grid_ref, filter)` | Applied filter and resulting grid state. Use quick search and the observed `dialog_ref` in an active dialog grid. |
| `open_record(tab_id, grid_ref, key)` | Record selected by business key from a grid or Generic Inquiry and the resulting card context. |
| `new_record(tab_id)` | New draft opened through the current screen's Insert command. |
| `set_field(tab_id, field_ref, value, visible_editor=false)` | Edit a verified field using its shared context reference. Use the exact visible caption and role `textbox` for the scoped text fallback. The result includes changed fields, validation, and any dialog opened by the edit. |
| `select_lookup(tab_id, field_ref, key)` | Selected value, dependent field changes, and validation messages. |
| `open_lookup(tab_id, field_ref)` | Rendered keys from the field's lookup dialog. |
| `save_record(tab_id, record_ref)` | Save evidence for the expected record and context. Return validation, observed completion, verified persistence, or a mismatch or unresolved verification for tracked edits. |
| `wait_for(tab_id, condition, timeout_ms optional)` | Wait for a field value, an open or closed dialog, a grid row count, or an idle screen. Return `met` or `not_met` with a compact screen summary. |
| `diagnose_screen(tab_id, include_trace optional)` | Context, errors, dialog, operation state, cached versions, and optional Trace in one call. |
| `read_record(tab_id, tabs optional, grid_limit optional)` | Header values plus the fields and bounded grid rows of the listed screen tabs. |
| `read_visible(tab_id, scope optional, container optional)` | Fallback read. Rendered text and controls (kind, caption, name, enabled, value) of the active dialog, the screen, or one container. |
| `press_control(tab_id, screen_id, label, role optional, container optional, record_ref optional, screen_ref optional, expect optional)` | Fallback click on one visible control in the active dialog or screen, applying the context, policy, and read-only checks of `invoke_action`. Use `role="popup"` with an observed popup reference as the label to dismiss an owned transient layer. |
| `set_tab_mode(tab_id, mode)` | Make a tab read-only. Every edit, save, and changing command is then refused. The contract has no way to lift it. |
| `get_evidence(tab_id optional, limit optional)` | Bounded log of calls and observations since backend start. It names targets and states and omits entered values. |

Read tools accept `max_bytes`. The backend cuts the largest lists to fit and marks the result `truncated`. `open_screen` and `new_record` return a compact summary with one shared `ref` (control reference = `ref` plus the control's name). `detail="full"` returns the whole snapshot. The operator policy has a `profile` (`read_only`, `edit`, `edit_and_process`) besides `allow` and `deny`. The facade compares its tool catalog with the backend's and answers `contract_mismatch` when they differ.

## Implementation and Acceptance

1. Establish independent startup and the stdio-to-backend link. Exercise both workspace configurations, including discovery while the backend is down, recovery without a client restart, and useful status for a conflicting or unavailable backend. Deliver `list_sites → open_site → get_site_info` from both clients before expanding the tool set.
2. Add training sign-in and capture the runtime DOM fixtures. Verify the standard form, filtering and bounded reading, opening a Generic Inquiry record, and reading the customized form.
3. Add field input, lookup, and separate save. The first live acceptance scenario creates a new project from an observed template on `PM301000` and verifies it after refresh. Treat a step the tools cannot perform as a missing general concept and record it in the backlog, not as a reason to add a scenario command. Run the complete scenario from both clients on the selected build. Check visible Chrome launch from a URL, demo sign-in, and resume after manual SSO on a suitably configured stand.
4. Provide separate checks for backend health and facade discovery, plus `python -m unittest discover` from the repository root. Cover MCP framing and version handling, WebSocket framing and connection loss, tab discovery, base URLs, version parsing, and DOM locators. Integrate checks for a closed tab, denied Chrome connection, expired session, unavailable `/entity`, duplicate labels, and incomplete grid coverage. Verify startup with a clean Python installation and Chrome.
5. Reuse the WebSocket and tab attachments as appropriate. Query targets once per connected Chrome for `list_sites`, batch DOM reads, and serve warm version reads from cache. Measure warm p50/p95 for the site list, screen snapshot, 50 available rows, and cached versions. Measure Chrome and Acumatica wait times separately for cold launch, version refresh, navigation, and `CommitChanges`. Record CDP call counts and response sizes. Set timing thresholds after baseline measurements on the target stand.

# Implementation tasks

Follow the dependencies in the [delivery sequence](README.md). Each stage below yields an independently testable capability. Use the [verification matrix](verification.md) when reviewing it.

## 1. Connect the two processes

1. Implement the two module entry points, local configuration loading, and a shared registry of tool signatures. Generate the facade's catalog from that registry. Discovery reads local definitions without contacting the backend or Chrome.
2. Implement bounded, newline-delimited UTF-8 JSON-RPC on stdio. Keep request IDs associated with their own tasks so cancellation or a slow call leaves discovery responsive. Write diagnostics to stderr. Handle malformed input, unsupported methods and revisions, end of input, and clean shutdown. Closing a facade ends only that client's activity.
3. Capture the installed clients' actual protocol revision and startup exchange. For handshake-based clients, handle initialization, capability declaration, and discovery. For clients declaring a revision per request, implement the discovery and request metadata required by that revision. Keep representative sanitized exchanges as fixtures and compare tool results across both modes.
4. Bind the backend to a configurable IPv4 loopback endpoint. Load a locally provisioned random credential, readable by the intended facade and backend accounts. Propose bearer authentication for all three routes. Keep the token out of command lines and tracked examples. Verify service identity and contract version before forwarding an operation. Disable redirects for authenticated loopback calls.
5. Implement the following internal HTTP contract. Validate the route, method, credential, content type for JSON bodies, envelope version, operation, arguments, and size limits before dispatch. Agree on concrete time and size defaults in the config examples and exercise their boundaries in tests.

   | Route | Proposed behavior |
   | --- | --- |
   | `GET /health` | Liveness and service identity. Works before Chrome discovery. |
   | `GET /status` | Backend version, supported contract revision, and current Chrome connection states. Reading status does not launch a browser. |
   | `POST /invoke` | Accept `contract_version`, facade-generated `request_id`, `operation`, `arguments`, and a time budget. Return the matching ID with a typed result or a bounded error. |

6. Map invalid MCP envelopes to protocol errors. Map execution failures to structured tool results carrying a stable code, actionable message, and known outcome. Distinguish backend offline, authentication failure, incompatible backend, pending browser confirmation, and an empty collection of sites. On cancellation, stop queued work and propagate cancellation or expiry to the backend. Check the deadline again when acquiring a tab lock. A write already dispatched can have an unknown outcome.
7. Provide project-scoped config fragments for both clients and two independent smoke checks, one for authenticated backend health and one for facade discovery and invocation. Run them with each real agent sandbox against a backend started in an interactive session under a different Windows account. Test late backend startup, restart, and a port occupied by another service. Keep the agent sandbox active throughout.

## 2. Implement Chrome transport and deliver site discovery

1. Build the local WebSocket client on `asyncio`. Validate the Upgrade response and accept key, mask outgoing frames, reassemble fragments, handle interleaved ping/pong and close, and enforce time and message-size limits. A single reader routes responses by command ID and events by CDP session ID. On disconnect, fail outstanding futures and discard invalidated attachments.
2. Read `DevToolsActivePort` from the managed profile and any standard or additional data directories the operator opts in to discover. Connect to the local browser socket. Distinguish unavailable, pending confirmation, denied, and connected states when observable. A timeout alone gives a timeout result. A discovery call can return accessible instances while another instance awaits approval.
3. Implement `list_sites(retry_chrome=false)` with one `Target.getTargets` per connected browser on the warm path. Retry a declined, timed-out, or cancelled confirmation for the same unmanaged endpoint only on explicit request. Use configured sites and URL markers to identify candidates before a short DOM probe. Maintain opaque tab IDs scoped to the browser instance and target lifetime. Refresh the inventory on reconnect and invalidate closed targets. Return known versions from cache.
4. Implement `open_site(url)` for HTTP and HTTPS. Prefer the managed browser and reuse an already connected instance when available. When needed, launch visible Chrome with a dedicated persistent data directory and `--remote-debugging-port=0`. Serialize launch for the same profile to avoid simultaneous starts. Bound the wait for CDP and page readiness. Return the new tab ID and its observed state.
5. Resolve the base from the actual site URL and confirmed application path. Preserve the scheme, host, nonstandard port, and virtual directory. Treat login queries as navigation data. Test root and virtual-directory installations on the same origin. On navigation, revalidate the tab-to-site mapping before using cached metadata or controls.
6. Implement `get_site_info(tab_id, refresh=false)`. From the confirmed site, request `<base>/entity` once with JSON accept and omitted credentials. Parse the two fields independently. Cache by normalized base URL with source and timestamp. Coalesce simultaneous refreshes for one base. Treat redirects to login, non-JSON, missing fields, and denied access explicitly. Use the visible About dialog for a build fallback when accessible and report an unknown database version with the reason.
7. Deliver the first live slice on both clients. Capture visible tenant, company, branch, screen, and login state when available. Run with an existing browser and from a cold managed profile. Distinguish the Acumatica build from its database version in every result.

## 3. Establish sign-in and locate controls on the target build

1. Implement `sign_in_demo(tab_id, profile optional)` with a backend-local default profile and optional named profiles. Use `admin` as the typical configured training login and supply its training password locally. Retain the documented U100 account as a separate named profile. Bind each profile to its normalized training site and optionally a named tenant. Verify the form, destination, and any required tenant selection immediately before input. Read secrets in the backend and pass them only to the verified form. Return an existing authenticated session as such. For an ambiguous tenant, SSO, MFA, or mandatory password change, return a manual step and resume through the same tab after operator interaction. Keep first-time administrator setup manual.
2. Select a standard entry screen (candidate `PM301000`), a GI with a navigable key, and a customized Modern UI screen. Inspect the shell and each screen with the target user's permissions. Compare rendered controls with `WebSites/Pure/Site/FrontendSources/screen/src/screens/PM/PM301000/`, the selected screen's extensions, and `systemScreens/GenericInquiry.ts` under the same screen source root.
3. Capture minimal rendered fixtures that preserve view, container, field identity, accessible roles and labels, active panels, and relationships between grid and toolbar. Include a lookup, a modal, duplicate labels, a translated label, and a customized field. Replace business values with synthetic values and remove login data, hidden tokens, cookies, and session identifiers before saving fixtures. Record the build and scope each fixture represents.
4. Define serializable `field_ref`, `grid_ref`, and `record_ref` values before publishing dependent tools. Bind a control reference to the tab, screen, view, container, and technical name when available. Retain role and caption for fallback. Build record references from observed site, tenant, screen, key fields, and applicable company and branch. Re-resolve references in the active rendered scope at use time. Return bounded candidates for ambiguity.

## 4. Deliver navigation and reading

| Tool | Implementation and completion condition |
| --- | --- |
| `open_screen(tab_id, screen_id)` | Navigate by ScreenID through the shell. Wait for the new form, substitute list, permission message, or unsaved-changes dialog. Return the actual resulting context. |
| `inspect_screen(tab_id)` | In a single DOM pass, collect visible context, active section or dialog, field and grid references, separate toolbar actions, and validation messages. Produce a bounded snapshot that the next tool can consume. |
| `read_grid(tab_id, grid_ref, limit)` | Resolve the intended grid, read column identity and rows in a batch, and return the applied filter, row keys when visible, coverage, and truncation reason. Account for paging and virtualized rows. |
| `filter_grid(tab_id, grid_ref, filter)` | Define supported operators and typed values from the actual filter UI. Apply the filter to the identified grid. Wait for the applied filter and a completed refresh, including the valid zero-row case. |
| `open_record(tab_id, grid_ref, key)` | Match the business key, including composite keys. Follow the row's own navigable link. Handle a card appearing in the current tab or a new tab and return its tab and record references. Report ambiguous or missing matches together with search coverage. |

Use the browser's visible controls and supported actions under the current permissions. Scope lookup to the active dialog or section, including separate grid toolbars and the form's More menu. Detect redraws and refresh references after navigation. Demonstrate a localized or duplicate-caption case and a customized field before treating a locator as reusable.

## 5. Deliver field entry, lookup, and save

1. Route all operations that alter a tab, including navigation and filtering, through the backend's per-tab queue. Recheck context after acquiring the lock. Preserve independent progress on unrelated tabs. Surface an unsaved-changes dialog so the user can resolve it.
2. Implement `set_field(tab_id, field_ref, value)` via Chrome input. Capture the current value and relevant dependents before editing. Commit the control using its observed user interaction and wait for accepted value, dependent changes, or validation. Verify a `CommitChanges` field that redraws part of the screen.
3. Implement `select_lookup(tab_id, field_ref, key)`. Open the selector, scope the search to that dialog, select a unique key, and verify both the returned field value and dependent state. Return candidates or validation messages when the lookup cannot resolve the key.
4. Implement `save_record(tab_id, record_ref)` as a separate action. Immediately before input, compare the current site, tenant, screen, business key, company, and branch with the expected record where applicable. Check dirty state and action availability. Wait for completion or validation feedback. If the connection drops after dispatch, inspect the record and report the evidence or unknown outcome. Never automatically repeat a save with an indeterminate outcome.
5. Use identifiable training records for the two clients. Read the initial value, edit, save, refresh, and read the value again. Exercise a stale reference after another client navigates the tab. Reserve Release, Process, and Delete for separately defined workflows.

## 6. Package and qualify

Ship the two entry points, local setup examples, operator commands, and tests together. Exercise setup from a consuming workspace with a clean supported Python installation and Chrome. Include diagnosis for wrong account or profile, unreachable backend, conflicting service, denied Chrome consent, expired session, and unavailable version endpoint. Run the acceptance scenarios and publish the measured baseline with the release evidence described in the [verification plan](verification.md).

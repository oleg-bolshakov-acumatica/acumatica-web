# Verification evidence

The facade and backend were tested as separate Windows processes using Python 3.14.4. The implemented catalog covers sites, training sign-in, Modern UI inspection and navigation, grid operations, lookups, field updates, new records, and guarded saves.

| Check | Observation |
| --- | --- |
| Facade discovery with the backend stopped | The full tool catalog is available over stdio. Calls report backend availability separately. |
| Backend startup, restart, and token validation | The existing facade resumes calls after startup and restart. A wrong token produces an authentication error. |
| CDP and site flow with a local WebSocket peer | Discovery, a new tab, virtual-directory recognition, both versions, cached reads, forced refresh, and closed tab behavior were exercised through MCP. |
| QA login page via direct HTTP | HTTP 200. The response contained the Acumatica username and password controls and the sign-in button. |
| QA version endpoint via anonymous direct HTTP | HTTP 200. `version.acumaticaBuildVersion` and `version.databaseVersion` both returned `27.150.0017.0158`. Each field is reported independently by the MCP contract. |
| Installed Chrome | The interactive Chrome 158.0.8127.108 session accepted CDP after the operator enabled debugging and confirmed attachment. The isolated headless test launch encountered Windows access denied in Chrome's process setup. |
| Installed client probes | Codex 0.177.3 exited during local app-server startup with Windows access denied. Claude Code 2.1.341 timed out during the local server status probe. The implemented protocol modes were exercised by stdio tests. |

## Live QA project

| Property | Observation on 2026-12-12 |
| --- | --- |
| Instance | `http://bel-hyp-qa-065.int.adds.acumatica.com:30257/` |
| Application and database versions through Chrome | `27.150.0017.0158` for both fields |
| Screen | `PM301000`, Projects Modern UI |
| Context | Single tenant, Revision Two Products, Products Wholesale |
| Template selected via lookup | `BUDFCSTEX`, selected from the observed options and read back before Save |
| Project ID assigned by Acumatica | `PR00000031` |
| Description | `MCP QA template BUDFCSTEX 2026-12-12` |
| Persistence evidence | Save reported the new project ID. After a Chrome reload, the same project ID and description were observed on its card. The initial renderer exposed the selected template before Save and dropped it from the snapshot once it became a read-only selector. The adapter now reads the selector's display value. |

The authenticated acceptance path used the project facade and backend. The target workspaces still need their own client registration and cross-account run. Managed Chrome launch from the restricted session and a separate SSO continuation scenario remain open.

To run the optional installed Chrome tests with a disposable profile and fixture site, set `ACUMATICA_TEST_CHROME` to the installed executable and run `python -m unittest tests.test_integration`. Run them in an interactive environment that permits Chrome to start its child processes. [Acceptance plan](verification.md) · [Modern UI notes](modern-ui.md)

## Live observations for the evolution strategy

On 2026-12-13, the independently started backend and the stdio facade connected to the existing signed-in managed Chrome session on the same demo. The session was single-tenant. These checks used the installed proxy, scoped CDP probes for UI operations outside its current catalog, and the project's benchmark. The strategy review left business records and features unchanged.

| Surface | Observation | Implication |
| --- | --- | --- |
| Exact ScreenID search | Entering `PM301000` in the shell's `#searchInput` returned one Menu Items result titled Projects. Its rendered link used a client-side action instead of a navigable URL. The Settings menu displayed `CST.PM.30.10.00` on the same screen. | Treat shell lookup and confirmed navigation as separate evidence. Preserve the observed customized identity when normalizing a requested ScreenID. |
| Toolbar and tabs | Projects rendered duplicate toolbar entries for some commands. The primary Run Billing entry exposed `data-cmd="Bill"` and `itemid="MainToolbarts_Bill"`. The Tasks, Revenue Budget, and Invoices headers exposed technical `tabid` values. In the previous live run some visible headers were clipped and required the tab bar overflow menu. | Use ownership, visible hit testing, and exact technical identifiers in MCP. |
| About and Trace | Settings was rendered in the active Modern UI frame as `#pnlSettings`; the portal menu exposed technical items `about` and `trace`. About displayed `27.150.0017.0158` inside `pnlAbout`. Trace opened as a separate same-site Chrome target at `/Scripts/Trace/index.html`. This check verified opening the Trace view. Entry parsing and correlation still need validation. | Use scoped menu control and same-origin target tracking in MCP. Interpret selected diagnostic evidence in the skill. |
| Billing and LongRun | In the prior QA run, single-project billing exposed an aborted LongRun message identifying the inactive financial period `01-2027` for `PRODUCTS`. The later explicit-date run on `PM503000` reported one processed row. MCP read invoice `AR016555`, `100.00 USD`, and `Balanced` on project `PR00000031`. The processing screen used a separate window-context segment in its route. | Read the banner, processing dialog, and invoice as distinct observations. Keep the choice of recovery and completion evidence in the skill. |
| Features | A read-only probe reached `CS100000`, but the first ready snapshot did not identify the feature checkboxes. The feature-change workflow is grounded in the form reference and still needs rendered-control acceptance. | Verify the feature group and activation state from the hydrated form before enabling edits. |

### Warm baseline

The stdio benchmark collected 20 samples per operation on the Projects screen after one warm-up call. Values are end-to-end milliseconds from the calling process and bytes of the structured response. The run did not collect backend CDP timing or a 50-row grid sample.

| Tool | p50 ms | p95 ms | Response bytes |
| --- | ---: | ---: | ---: |
| `list_sites` | 42.2 | 51.9 | 715 |
| `inspect_screen` | 93.6 | 109.3 | 35,689 |
| `get_site_info` with warm cache | 32.0 | 50.7 | 562 |

The full Projects snapshot was about 35 KB. Use this baseline to evaluate targeted reads alongside latency. A live multi-tenant selection and complete runs from both consuming clients remain acceptance cases. [Evolution strategy](../strategy/README.md)

## Standard control slice

| Check | Observation |
| --- | --- |
| Targeted inspection on QA Projects | On `PR00000031`, `inspect_screen` identified `CustomerID` as a lookup. The focused result was 1,281 bytes and the full form snapshot was 35,471 bytes on the same screen. Both were read through the stdio facade. |
| Native tabs on QA Projects | `select_tab` activated `TasksTab` by technical ID. A separate grid read verified all six project tasks. Repeating the selection by the exact visible caption returned `unchanged`. The original screen tab was restored. |
| Accessible and overflow fallbacks in Chrome | The [control fixture](../../tests/fixtures/modern-project.html) exercised a technical tab ID, an item available only through the owning overflow menu, an accessible custom tab, and rejection of an ambiguous caption across tab bars. |

The new code ran through a separate temporary proxy attached to the existing managed Chrome profile. The previously running proxy was left available. [Modern UI control groups](../strategy/modern-ui-controls.md)

## Diagnostics, controls, and Help

| Check | Observation |
| --- | --- |
| Proxy request console | A separate proxy logged correlated request starts and terminal outcomes. A rejected request in the process suite returned the same error through stdio and omitted its URL and synthetic credentials from the proxy log. |
| LongRun and processing | The demo `PM503000` dialog reported one processed item and zero errors, warnings, or remaining items. The Chrome fixture also verified a LongRun warning and a bounded wait on an unchanged observation. |
| Trace | The tool opened the verified child view from demo Projects, listed matching requests, and read messages when the current request contained them. The fixture verifies a scoped error message and credential redaction. |
| About | The demo About dialog displayed `27.150.0017.0158` in a disposable Chrome tab. The stdio call took 12.6 s on the cold path and 43 ms on the following cached call. The normal version probe separately reported the database version from `/entity`. |
| Screen discovery | Search for `PM301000` returned a Projects candidate on the demo. One rendering exposed the alternate menu ScreenID `PM3010PL`; a caption-only rendering remained unverified. The fixture verified an exact match for a dotted ScreenID request. |
| Contextual Help | The demo Projects screen exposed up to 20 returned titles through its Help pane. A warmed call completed in 0.47 s at the proxy. The fixture verified reading a named section, opening and reading a related article, removing sensitive query parameters, and dismissing inline Help. |
| Editors, tenant, and feature workflow | In Chrome fixtures, the facade selected a native dropdown option, updated an exact grid cell, dispatched an approved command, selected a non-default tenant, and validated both enabling and disabling a feature. The feature fixture reached Enable through the owning More menu using its exact caption. Live QA feature settings were not changed. |
| Installed clients | The installed Codex CLI probe exited with Windows access denied. Claude Code did not confirm an MCP invocation and a direct retry expired. The fixture and demo runs used the project stdio facade with a separate proxy. |

The standard-library suite and the managed-Chrome fixture exercise different boundaries. Local protocol tests cover discovery and invocation. The fixture covers the rendered controls across actual Chrome input, including a general fallback. Deployment in the consuming workspaces remains an acceptance step. [Development plan](../strategy/mcp.md)

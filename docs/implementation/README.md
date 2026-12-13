# Acumatica Site MCP implementation plan

The first delivery lets an engineer discover an Acumatica tab and read both version fields from either Codex or Claude Code. The next delivery covers sign-in, inspection, and navigation in Modern UI. The final delivery edits and saves a training record and verifies the persisted result. All stages target Windows, Python 3.11+ with its standard library, and installed Google Chrome.

Use the [implementation tasks](tasks.md) to build each stage and the [verification plan](verification.md) to determine which behaviors have been demonstrated. The commands and package paths below describe the proposed implementation.

## Delivery sequence

| Stage | Depends on | Deliverable | Exit evidence |
| --- | --- | --- | --- |
| 1. Workspace integration | Installed Codex and Claude Code, two usable Windows identities | Independent backend, stdio facade, versioned local HTTP contract, project configuration examples | Both real sandboxes discover tools offline and reach the same backend after it starts under the selected account. |
| 2. Chrome and site metadata | Stage 1 | Chrome attach and launch, tab discovery, version lookup | Each client completes `list_sites → open_site → get_site_info`. Anonymous live results and any fallback are recorded distinctly. |
| 3. Sign-in and screen evidence | Stage 2, access to a configured training instance | Training profile, manual sign-in continuation, sanitized fixtures, stable control references | The operator can resume in the same tab. Rendered fixtures cover the shell, standard form, GI, and customized screen. |
| 4. Read and navigate | Stage 3 | Screen inspection, grid filtering, bounded reads, and opening a card by business key | Each client follows a GI row into the expected card and reads the customized form. |
| 5. Edit and save | Stage 4, identifiable training record | Field input, lookup, dependent changes, guarded save, recovery | Each client saves a training change and verifies it after refresh. A stale record reference cannot save another record. |
| 6. Qualify the release | Stages 1–5 | Clean installation run, failure matrix, performance baseline, operator instructions | Results identify client, build, tenant, observed behavior, timings, and remaining gaps. |

Build unit and fixture checks alongside their corresponding stage. Work on protocol and transport fixtures can proceed while arranging access to the target build. A live result is required to claim that the corresponding integration scenario passed.

## Implementation layout

| Proposed location | Responsibility |
| --- | --- |
| `acumatica_mcp/` | `python -m acumatica_mcp`, MCP lifecycle and cancellation, bounded stdio reader, local HTTP client, MCP error and result rendering. |
| `acumatica_proxy/` | `python -m acumatica_proxy`, configuration, authenticated HTTP service, Chrome lifecycle and CDP, Acumatica operations, per-tab coordination. |
| `acumatica_proxy/dom/` | Shipped, reviewable JavaScript helpers for observing the rendered application and locating controls. |
| `acumatica_contract/` | Shared tool names, argument definitions, result shapes, limits, and error codes. Both processes validate the same operation contract. |
| `examples/` | Project configuration fragments for Codex and Claude Code and placeholder operator settings. |
| `tests/` | Discoverable standard-library tests, local HTTP and WebSocket peers, sanitized version and DOM fixtures. |

Run the backend from the project root under the selected account. Register the facade using an explicit Python executable and a working directory or module path that resolves from the consuming workspace. Leave Chrome profiles, backend credentials, and training overrides under local operator control. Use `python -m unittest discover` from the project root for the offline suite.

## Reference material

- The project operating contract defines both tiers, the QA target, the tool catalog, and the acceptance scope. The original Chrome plan supplies browser behavior, product references, and benchmark requirements. [AGENTS.md](../../AGENTS.md) · [Original implementation requirements](../../acumatica-mcp-plan.md)
- In the engineering checkouts, consult `codex-acwl/db-proxy/README.md`, `db-mcp/core/BackendClient.psm1`, and `db-mcp/scripts/Check-Mcp.ps1` for independent startup, service identity checks, and recovery. Use `codex-acwl/.codex/config.toml` and `claude-acwl/.mcp.json` as registration examples. Pick a configurable browser backend port distinct from the SQL proxy's default 8765.
- Use `codex-acwl/docs/CODE_NAVIGATION.md` to locate the matching product revision. The screen HTML, TypeScript, screen extensions, shared GI implementation, and `tests/Selenium/TestsProjectConstruction/` supply names and candidate workflows. Validate each candidate against the actual UI, enabled features, and access rights.

## Decisions that depend on the target environment

Determine the required MCP revisions and loopback reachability in Stage 1. Record the Chrome build and interactive session used for attach or launch in Stage 2. Select the training tenant, record, GI, customized screen, and SSO-capable instance for Stages 3–5. The supplied QA login URL is an anonymous verification target. Service-mode hosting remains open. Fix timing budgets after the first measured baseline.

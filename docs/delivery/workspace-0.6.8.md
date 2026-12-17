# Acumatica Site MCP 0.6.8

## Changes

- The adapter reads the Modern UI application's dirty state before navigating. An authorized reload can discard changes on both keyed and recordless screens. `open_screen(key=...)` opens and verifies an existing record, including routes that resolve an observed part of a composite key.
- Grid rows use their stable model identity when available. Grid edits commit drop-down, textarea, masked-date, and duration values through the application's own editor behavior. `read_grid` reports a recognized totals footer in `totals`. Save verifies tracked grid edits after reload on the new or existing record.
- Action inspection lists commands from the owning toolbar's menus, including disabled commands and their categories. Dispatch opens the owning menu when needed. The adapter excludes the off-screen measuring list and retains the visible toolbar-only list.
- `get_operation_status` can report `destination` and `origin_key` for operations that end on a different record in the same tab. Schema errors report `expected` when available. Missing training profiles describe the inline sign-in path, and stopped managed Chrome reports `not_running` in discovery.
- The base skill documents the new arguments, result evidence, and recovery steps. [QA defect register](../implementation/0.6.8-live-remediation.md)

## Workspace update

Both clients publish 28 tools with catalog `7d6c745167d02ca0`. Use `Install-Workspace.ps1 -Workspace <path> -Client <codex-or-claude> -Update`. Start with `-WhatIf`, then verify the installed files with `Check-Delivery.ps1`. The update preserves the standalone backend topology and local settings. [Delivery runbook](workspace-delivery-plan.md#updating-an-existing-delivery)

The operator restarts the backend from each owning installation and reconnects the MCP server so both processes use the updated catalog. The manual [ACWL full acceptance scenario](../acceptance/acwl-0.6.8-full-test-scenario.md) is supplied separately for replay in each client.

## Verification

- All 169 tests passed in the final isolated run, including six headless Chrome cases. The toolbar regression case covers the visible full list and the off-screen measuring list. A lookup fixture reported an unconfirmed edit in an earlier run that overlapped the QA replay. The focused case and the subsequent full run both passed.
- The four focused replay checks passed on QA 067 (application and database `27.150.0017`, tenant `single`). New project transaction `PM00002311` saved with seven verified edits. A separate exact-key reopen confirmed the detail values. The replay also exercised guarded discard and a currency-rate drop-down edit with the header key retained. [Live verification](../implementation/0.6.8-live-remediation.md#6-session-log)
- `codex-acwl` and `claude-acwl` passed `Check-Delivery.ps1` and offline facade discovery with MCP revision `2025-11-25`. Repeat installer dry runs reported zero copies, removals, and drift. Local settings, existing user files checked before delivery, and credentials matched their pre-update hashes. Both delivery ledgers exclude the manual scenario.

The full Projects & Construction replay remains pending through the installed clients. The AP payment menu and the first status response after Reverse remain explicit checks in that replay.

Processing-dialog Close (D6) and in-page Confirm Action (D16) remain open. The former needs a safe one-row processing run and the latter a suitable Compliance-enabled site. [Open findings](../implementation/0.6.8-live-remediation.md#4-defect-register)

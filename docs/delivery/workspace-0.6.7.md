# Acumatica Site MCP 0.6.7

## Changes

- Save reports completion separately from persistence. The verifier returns to the screen tabs that own the tracked fields or grid cells and reports any values it could not verify.
- Grid Delete requires an exact `row_target` and verified selection. The fallback uses the same checks. Form Delete uses the current record reference. The result preserves any pending confirmation or uncertainty about persisted removal.
- An authorized discard can recover an already-open Chrome `beforeunload` on the same record. Rendered prompts, completed processing dialogs, and owned toolbar or lookup popups use their respective scoped controls.
- The adapter supports plain-text entry in the verified body of an inline or same-site framed rich-text editor. It also recognizes editable duration inputs, masked grid dates, and standard form checkboxes. Lookup choices expose an observed key, caption, and key source.
- Missing write references report their argument paths. For an unlabeled visible control, the fallback accepts its observed ID with the control role.
- The base skill documents the current result states, exact Delete target, and recovery steps. [Remediation plan and verification](../implementation/claude-acwl-projects-construction-remediation-plan.md)

## Workspace update

Both clients publish 28 tools with catalog `19d50f68f56d2b2b`. Use `Install-Workspace.ps1 -Workspace <path> -Client <codex-or-claude> -Update`. Start with `-WhatIf`, then verify the installed files with `Check-Delivery.ps1`. The update preserves the standalone backend topology and the local settings and credentials. [Delivery runbook](workspace-delivery-plan.md#updating-an-existing-delivery)

The operator starts or restarts the backend from each owning installation and reconnects the MCP server so the running service and facade share the new catalog. Use the existing backend health and authenticated facade checks. Replay the focused cases through both clients on QA 067 and record the actual build, tenant, and results. Use verified disposable QA records for Delete acceptance.

## Verification

- All 159 tests passed with installed Chrome enabled, including six Chrome cases against local fixtures. The editor replay verified multiline plain text and clearing a rich-text field after reload, rejection of an inaccessible editor frame, and selection by a rendered caption with a verified committed key.
- Updated `claude-acwl` and `codex-acwl` from the same package. Both passed `Check-Delivery.ps1` and offline facade discovery with MCP revision `2025-11-25`. Local backend settings and credential files matched their pre-update hashes. The repeat installer dry run reported zero copies, removals, and drift in both workspaces.
- Backend smoke checks returned `backend_unavailable` on the existing standalone ports `8767` for Claude Code and `8766` for Codex. Owner startup, authenticated discovery, and the QA 067 replay remain pending.

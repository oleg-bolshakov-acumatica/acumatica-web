# Acumatica Site MCP 0.6.6 deployment

## Release contents

- The Modern UI adapter resolves More commands through their owning form or grid toolbar. It recognizes enabled custom rows, excludes category headings from command candidates, and applies the same availability checks to both click paths and the fallback read.
- Action results report newly observed LongRun starts and terminal statuses, including visible error notifications. The base skill follows the operation on the originating tab using its observation ID.
- Contextual Help recognizes Acumatica wiki screen links and exposes a verified topic URL while the article is pending.
- Backend checks use the owner configuration. Facade checks follow the installed client registration and report the effective loopback endpoint and failure category. [Feedback and live QA evidence](../implementation/workspace-0.6.5-feedback-plan.md)

## Update and verify

Update each existing workspace with `deploy/Install-Workspace.ps1 -Workspace <path> -Client <codex-or-claude> -Update`. Run with `-WhatIf` first and review the planned files and drift report. An ordinary update preserves the existing backend topology. The ACWL workspaces use standalone backend ports `8766` for Codex and `8767` for Claude Code. Run `deploy/Check-Delivery.ps1 -Workspace <path>` after installing each copy. [Workspace delivery runbook](workspace-delivery-plan.md)

Both clients publish 28 tools with catalog `f75e9df092c71be5`. After the operator restarts the backend from its owning installation, run its backend smoke check and an authenticated facade check with `-Invoke` from the consuming workspace. Verify that the running backend reports version `0.6.6`.

## Verification

`python -m unittest discover` passed all 151 checks with installed Chrome enabled. Both deployed copies passed `Check-Delivery.ps1`. Each update changed 12 managed files and two receipt files. The workspace inventories showed zero additions or deletions. The local backend configuration and credentials were byte-identical, and the product and test checkout heads were unchanged. A second installer dry run reported zero copies, removals, and drift in each workspace.

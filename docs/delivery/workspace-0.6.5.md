# Acumatica Site MCP 0.6.5 deployment

## Release contents

- The base `acumatica-site` skill, workspace router, and Claude operator define the same manual handoff. After the specialized tool and applicable MCP fallbacks are exhausted, the agent asks the user to perform the specific blocked step. An interrupted write calls for checking the original result first. The agent resumes from fresh evidence. [Skill](../../skills/acumatica-site/SKILL.md) · [Manual handoff](../../skills/acumatica-site/references/escalation.md)
- The Modern UI adapter verifies navigation from a rendered grid key and distinguishes a pending destination from a verified record. Read-only tabs inherit their mode. Masked keys can use corroborating evidence from the selected link in read-only analysis. Grid reads expose incomplete coverage, pager operations verify their target, and edit results include the observed cell and refreshed row identity when available. [QA verification](../implementation/workspace-0.6.4-s6-review-plan.md#5-implementation-evidence)
- A unique command in the verified scope can be brought into view before the click. Hit testing still checks that the intended button can receive the click.
- When a selector moves focus to the results during search, the tool checks the original dialog and query. It selects a row only when an exact visible match is unique.
- Save results distinguish application completion from independent persistence verification. The backend preserves known completion when the remaining call budget cannot cover the reread. Pending edits remain identifiable, and a fresh read uses the same value comparison as an edit. [Result states](../../skills/acumatica-site/references/results.md)
- The operator keeps configuration and token data in ignored local files. Facade, backend, skill, and client configuration are updated together with the existing installer. [Workspace delivery](workspace-delivery-plan.md)

## Update both workspaces

Choose the configuration of the backend installation that will own the shared process. In this example the Claude workspace owns it, and both clients connect to that backend. Separate standalone backends can keep their existing local configurations and use distinct ports when running at the same time.

Run the dry runs first. Address reported local drift before applying an update. Use the same commands without `-WhatIf` to deploy the checked revision.

```powershell
$toolkit = 'D:\Work\agents-lab\codex-lab\codex-web'
$codex = 'D:\Work\agents-lab\codex-lab\codex-acwl'
$claude = 'D:\Work\agents-lab\claude-lab\claude-acwl'
$installer = Join-Path $toolkit 'deploy\Install-Workspace.ps1'
$backendConfig = Join-Path $claude 'web-proxy\.local\config.json'

& $installer -Workspace $claude -Client claude -SharedBackendConfig $backendConfig -Update -ApplyDocs -WhatIf
& $installer -Workspace $codex -Client codex -SharedBackendConfig $backendConfig -Update -ApplyDocs -WhatIf
```

After updating both clients, close the old backend window and start `web-proxy\Start.ps1` in the owning workspace. Reconnect both agents' MCP sessions to reload the tool catalog and skill. A backend already listening under another workspace's configuration can reject authentication even when `tools/list` succeeds. Use the matching owner configuration or the existing shared descriptor.

```powershell
$check = Join-Path $toolkit 'deploy\Check-Delivery.ps1'
& $check -Workspace $claude
& $check -Workspace $codex
& (Join-Path $claude 'web-mcp\scripts\Check-WebMcp.ps1') -Backend
& (Join-Path $claude 'web-mcp\scripts\Check-WebMcp.ps1') -Invoke
& (Join-Path $codex 'web-mcp\scripts\Check-WebMcp.ps1') -Invoke
```

Expect version `0.6.5` and one matching catalog across both delivery receipts and the backend. Run one read-only Acumatica check through each agent. Include a blocked-operation handoff in the skill acceptance to confirm that the agent asks for a manual action and resumes only with current context.

## Known acceptance gaps

- The Primary List short-key case and a tracked Save were verified on QA. The linked invoice tab was correctly read-only. Correlating its full composite key to the source row still required a follow-up read.
- The original F3 and F4 hangs, a competing-edit Save on QA, and long virtual pagination need scenario-specific acceptance runs. The general recovery rules are in the base skill. [Known limits](../../skills/acumatica-site/references/known-issues.md) · [Review plan](../implementation/workspace-0.6.4-s6-review-plan.md)

## Deployment rehearsal

- The final revision passed 144 local checks and all three opt-in Chrome integration checks. Browser coverage includes a toolbar command above the viewport and an exact lookup result that takes focus during search.
- The candidate publishes 28 tools with catalog `f75e9df092c71be5`. Both scratch workspaces were installed from 0.6.4, updated to 0.6.5, and checked with `Check-Delivery.ps1`. The update preserved the local configuration and token in each workspace. Repeating the update copied zero files.
- The delivered Codex and Claude facades discovered the matching tool list and completed an authenticated `list_sites` call against the same candidate backend.
- Dry runs on the target workspaces found zero drifted files. The dry run planned 29 managed copies for Codex and 30 for Claude, plus the associated registration, router and delivery metadata updates. The target installations were checked at 0.6.4.

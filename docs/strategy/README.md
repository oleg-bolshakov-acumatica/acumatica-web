# Acumatica Site MCP evolution strategy

Make routine Acumatica Modern UI interactions predictable enough for the agent to request once, receive concise evidence, and continue. Keep the two-process design. The sandboxed Codex and Claude Code clients use the shared MCP contract. The independent Python backend owns Chrome, the browser session, and all Chrome DevTools Protocol input. Keep Windows, Python 3.11+ with its standard library, installed Chrome, and the project's shipped DOM helpers as the runtime baseline.

Read the [concept](concept.md) first: it defines what belongs to the MCP server, the base skills, and applied skills, and what the toolkit must never contain. This strategy follows the initial delivery. Tool names and result shapes below are proposals. Review changes to the tool catalog and action scope against the [project contract](../../AGENTS.md) before publishing them.

## What goes where

| Interaction | MCP backend | Agent skill |
| --- | --- | --- |
| Login and session reuse | Recognize the site and login form, reuse the authenticated tab, submit a configured profile, select an exact tenant where applicable, and return a specific authentication state. | Choose the site, profile, and tenant from the task. Resume the same tab after operator interaction. |
| Screen discovery and navigation | Find an exact ScreenID in the visible site search. Open a known screen and verify the resulting route, form or inquiry, and context. | Interpret a missing screen in light of role, features, and tenant. Choose a different screen only if it serves the requested task. |
| Toolbars, menus, tabs, selectors, and editors | Resolve standard controls from their rendered identity, take the scoped action, and report resulting UI changes. Provide bounded discovery for controls outside the standard path. | Choose the screen, menu path, action, field, or value appropriate to the workflow. Use discovery when the standard path reports a specific blocker. |
| Long-running operations | Read and normalize the observed LongRun banner or processing dialog. Provide a compact observation and optionally a short wait for a change. | Own the execution follow-up. Decide how long to monitor, what outcome proves success, when Trace is worth opening, and how to continue after a warning or error. |
| Trace | Open Trace from the originating screen. Return bounded, redacted entries and optional details for selected rows. | Correlate entries with the action and current result, explain the likely cause, and choose a supported recovery or report the evidence gap. |
| Version and About | Reuse the version cache and read both fields from `/entity`. Support a targeted read of the visible About dialog. | Request a fresh or About-sourced value when the task needs the displayed build or when evidence conflicts. |
| Contextual Help | Open Help bound to the current screen, list its relevant titles, and read or open an exact topic using the existing browser session. | Decide when the form reference, a related how-to article, or the official ScreenID documentation is needed to interpret the UI. |
| Enabling or disabling features | Provide screen discovery, checkbox inspection and editing, and guarded dispatch of supported actions. | Use the `CS100000` workflow. Check dependencies and licensing, apply the requested feature change, and verify the active state and its effect. |

Move a repeated step into MCP when it can be expressed with stable inputs, a narrow scope, and an observable result across target builds. Keep choices involving intent, deadlines, interpretation, dependencies, or the significance of a result in the skill. Promote a repeated workflow to a composed backend operation only after measurements show that its inputs, stop conditions, and failure handling are stable. Reuse an existing tool when it can express the new behavior clearly.

The [Modern UI control groups](modern-ui-controls.md) map each baseline interaction to its standard and general fallback paths. Qualify both paths against the same target and postcondition before calling a scenario complete.

## Delivery order

The first control slice delivers targeted inspection and in-screen tab selection with overflow and accessible-tab support. It ships with the initial [Acumatica Site skill](../../skills/acumatica-site/SKILL.md). The following order governs the remaining diagnostics, navigation, and workflow work.

1. **Runtime evidence and diagnostics.** Turn the demo findings into sanitized fixtures and measure the existing warm paths. Add request logging to the dedicated backend console, following the operational pattern of `db-proxy`. Implement compact LongRun observations, screen-scoped Trace and About reads, and prompt returns for clear UI outcomes. Build the first skill reference for monitoring, error triage, and postcondition checks alongside those tools.
2. **Session, screen search, and controls.** Improve sign-in and tenant selection, implement exact ScreenID discovery, and build one shared control resolver for actions, menus, tabs, and editors. Expand the skill with discovery and fallback guidance as the capabilities become available.
3. **Reusable workflows.** Add and test the feature-management and menu workflows in the skill. Use the existing project and billing scenario as an end-to-end regression, then test on a permitted multi-tenant site, a second build or customized screen, and both actual consuming clients. Version the contract when a change requires it and ship the skills and deployment notes from this repository.

Use the [MCP implementation plan](mcp.md) and [skill plan](skills.md) together. The measured starting point and the live demo observations are recorded in the [verification evidence](../implementation/development-evidence.md).

---
name: acumatica-site
description: Interact with a live Acumatica ERP site in Modern UI. Use for screen navigation, menus, forms, grid and lookup interactions, feature workflows, and checking operation results through the Acumatica Site MCP.
---

# Acumatica site

Use the Acumatica Site MCP with the user's intended site and tab. When the task specifies a tenant, verify it in the authenticated session. Pass a known ScreenID to `open_screen` and verify the returned screen or inquiry. Observe a field, grid, or record reference on the current screen before using it. Keep saving a record separate from editing.

Expect cold loads after Chrome starts, after sign-in, and when opening a form, tab, or selector for the first time. Later calls in the same session may be faster. Reuse the returned tab and wait for the control or record needed next. Use [operation follow-up](references/operations.md#cold-loads-and-readiness) for provisional results.

Use the dedicated tool first. If it cannot establish the target, inspect the smallest relevant area and use the exact technical identity or a unique visible caption in its owner. Read [standard controls and fallbacks](references/controls.md) for choices that depend on the control type. When a tool reports an uncertain outcome after dispatch, inspect the current state before trying another input.

Use [operation follow-up](references/operations.md) when a request involves a long-running operation, an application error, Trace, or changing the feature set. A status message is evidence for the workflow. Verify the effect the user requested in the relevant record, document, or setting.

Read [contextual Help](references/help.md) when an unfamiliar screen, action, field, or eligibility rule affects the next decision.

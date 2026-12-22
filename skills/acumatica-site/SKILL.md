---
name: acumatica-site
description: Work in a live Acumatica ERP site in Modern UI through the Acumatica Site MCP. Use for opening and reading screens, forms, grids, lookups, tabs, toolbar and dialog commands, long-running operations, Trace, and sign-in on a training site. It carries general Acumatica and Modern UI practice only, no business workflow.
---

# Acumatica site

This skill covers how to operate any Acumatica screen economically and safely. It holds no business scenario. A task such as analyzing a support request supplies its own goal and the screens involved.

The tools act as a careful user acts in Modern UI: every change goes through the rendered screen, and every result states what was observed. Trust a result only as far as its evidence goes. When the tools cannot perform or verify a step, report the gap and follow rules 11, 12 and 14. Do not work around it with another browser channel, page scripts, or repeated input.

## Operating rules

1. **Reuse one tab.** Call `list_sites` once, keep the `tab_id`, and call it again only after `stale_tab` (the tab closed or the backend restarted).
2. **Read narrowly.** Call `inspect_screen` with a `target` (`fields`, `grids`, `actions`, or `tabs`, plus `name`, `view`, `container`) instead of the whole screen. Read a grid with the smallest `limit` that answers the question. Mutating tools already return the changed fields, errors, and the record reference, so do not re-inspect after each one.
3. **Address controls briefly.** Take the shared `ref` from the last screen result. Copy it in full when building a field or grid reference, then add the control's `name`. Use `view` or `container` to separate duplicates. Use the current `record_ref` for actions on a record and `screen_ref` from `ref` for an action on a screen without a record.
4. **Verify the effect.** Use `expect={field,value}` for a known short transition, or read the exact record or field afterwards. Follow a long operation through its originating observation. For an unknown outcome, read before deciding on recovery, and never repeat a write blindly. Retry a rejected preflight once after you observe that its blocker cleared.
5. **Keep editing and saving separate.** If another tab changed a clean record, refresh it before editing. Review changed fields, cells and validation, then call `save_record` with the current `record_ref`. Read its `verification` evidence. If persistence was not verified, reread the edited values in the saved record before continuing.
6. **Search by name.** To find a screen whose ScreenID you do not know, use `find_screen(query="<screen name>")`, or add `open=true` to open it. Do not probe ScreenIDs.
7. **Read the built-in Help for an unfamiliar screen.** Call `get_screen_help(tab_id)` once on the screen before acting on it, and `get_screen_help(tab_id, topic=<heading>)` for the section that matches the task. Help explains the purpose of the screen, its commands, and the order of steps. Use it to choose commands and fields instead of trial and error, then `close=true`. Treat Help as guidance. The screen's own state and messages decide what is true.
8. **Prefer the combined reads.** `read_record` returns the header, the listed screen tabs, and bounded grid rows in one call. `diagnose_screen` returns context, errors, operation state, versions, and optionally Trace. `wait_for` waits for a field value, a dialog, a row count, or an idle screen. Use `max_bytes` on a read when the answer must stay small.
9. **Analyze without changing.** Use `set_tab_mode(tab_id, "read_only")` at the start of an analysis. The tab then refuses every edit, save, and changing command for the rest of the backend run, and tabs it opens inherit the mode. Use a different tab for later test edits. Check the effective mode of a linked destination before continuing there. Use a verified grid link to open an existing record. Cite `get_evidence` for what the session saw.
10. **Do not conclude from an unsettled page.** Zero rows, an empty field, or an unchanged value right after navigation, an action, or a save can precede the data. A result with `settling`, `rows: null`, `empty_confirmed: false`, or `unknown` is not an answer. Wait with `wait_for` (`grid_rows`, `field_value`, `idle`) or read again, then conclude. Treat a grid as empty only when it shows its empty marker or two reads agree after `wait_for(idle)`.
11. **Use the applicable fallback.** Read the tool's `fallback` hint. Use scoped `read_visible` and `press_control` for a click. For an editable textbox, use the field or grid text fallback. Recheck the intended result with the same record context.
12. **Ask for a manual step when MCP paths are exhausted.** If the standard tool and the applicable MCP fallbacks cannot complete or verify the operation, stop trying. Ask the user to perform the specific blocked step in Acumatica and confirm the result. Name the screen, record, and expected outcome when known. If a write may already have reached the server, ask the user to check its effect before doing it again. Respect site and operator restrictions. Follow [when to stop and ask](references/escalation.md) to resume from a fresh observation.
13. **Use site tools for requested or accepted live work.** The user starts the backend. If the running backend reports managed Chrome as `not_running` or there is no tab for the intended site, call `open_site` with the intended URL. The MCP can start managed Chrome and open the tab as part of the task. When an unrequested live check would help, offer it as described in [offering](references/offering.md).
14. **Record toolkit problems as you work.** Append meaningful Web MCP findings and workarounds to the workspace's `.session-notes/web-mcp/feedback.md`. Follow [Web MCP feedback](references/feedback.md).

## Where to read more

- [Result states and the action for each](references/results.md)
- [Controls: standard path and fallback](references/controls.md)
- [Operations, cold loads, Trace, long-running work, feature switches](references/operations.md)
- [Contextual Help](references/help.md)
- [When to stop and ask](references/escalation.md)
- [Localization and rights](references/localization.md)
- [Navigation patterns](references/navigation.md)
- [Test-site sign-in and default credentials](references/sign-in.md)
- [Web MCP feedback](references/feedback.md)
- [Version-specific Web MCP limits](references/known-issues.md)
- [Offering a live check (never start it unasked)](references/offering.md)
- [Behavior checks for this skill](references/checks.md)

## Acumatica concepts that apply everywhere

- A screen is identified by a ScreenID. A form with record navigation has a key made of its leading header fields. A new card shows `<NEW>` until the first save generates the key.
- Business Date and the company and branch are shell settings. Use `inspect_shell` when they matter to the task. Reinspect the screen and its parameters after a requested change. [Shell controls](references/navigation.md#shell-controls)
- Selecting a lookup value or changing a field can change dependent fields and can open a confirmation dialog. Read `changed_fields` and `dialog_detail` before continuing.
- An entry form is often reached through its Primary List, a Generic Inquiry with its own ScreenID. See [navigation patterns](references/navigation.md).
- Form and grid toolbars are separate scopes. A command can sit in the toolbar's More menu. Name the command by its technical name or exact caption.
- The first load after Chrome starts, after sign-in, or on first use of a tab or selector can be slow. Wait for the next control you need, not for the page.
- A long-running operation is observed through `get_operation_status`. Its completion banner is evidence. Confirm the business effect in the affected record.
- For a test site that needs login, use [the sign-in procedure](references/sign-in.md) to choose supplied credentials, a known training profile, or the one-time standard demo login. Ask for the exact tenant if the form requires a choice.
- Visible labels depend on localization and user rights. A screen or command can be absent for the signed-in role. Report that instead of working around it.

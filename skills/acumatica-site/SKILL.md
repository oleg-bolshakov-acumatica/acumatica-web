---
name: acumatica-site
description: Work in a live Acumatica ERP site in Modern UI through the Acumatica Site MCP. Use for opening and reading screens, forms, grids, lookups, tabs, toolbar and dialog commands, long-running operations, Trace, and sign-in on a training site. It carries general Acumatica and Modern UI practice only, no business workflow.
---

# Acumatica site

This skill covers how to operate any Acumatica screen economically and safely. It holds no business scenario. A task such as analyzing a support request supplies its own goal and the screens involved.

## Operating rules

1. **Reuse one tab.** Call `list_sites` once, keep the `tab_id`, and call it again only after `stale_tab` (the tab closed or the backend restarted).
2. **Read narrowly.** Call `inspect_screen` with a `target` (`fields`, `grids`, `actions`, or `tabs`, plus `name`, `view`, `container`) instead of the whole screen. Read a grid with the smallest `limit` that answers the question. Mutating tools already return the changed fields, errors, and the record reference, so do not re-inspect after each one.
3. **Address controls briefly.** `open_screen`, `new_record`, `inspect_screen`, and mutation results carry one shared `ref` (`tab_id`, `screen_id`, and the `record_key` or `draft_id` when the record has one). A control reference is that `ref` plus the control's `name`. Add `view` or `container` only to separate duplicates. Take the reference from a result, never from memory.
4. **Verify the result, not the dispatch.** After an action whose effect matters, pass `expect={field,value}` to `invoke_action`, or read the exact record or field afterwards. Follow a state of `unknown` with a read before any retry. Never repeat a write blindly.
5. **Keep editing and saving separate.** Edit, review `changed_fields` and `validation`, then call `save_record` with the current `record_ref`. Re-read the saved record after a refresh.
6. **Search by name.** To find a screen whose ScreenID you do not know, use `find_screen(query="<screen name>")`, or add `open=true` to open it. Do not probe ScreenIDs.
7. **Read the built-in Help for an unfamiliar screen.** Call `get_screen_help(tab_id)` once on the screen before acting on it, and `get_screen_help(tab_id, topic=<heading>)` for the section that matches the task. Help explains the purpose of the screen, its commands, and the order of steps. Use it to choose commands and fields instead of trial and error, then `close=true`. Treat Help as guidance. The screen's own state and messages decide what is true.
8. **Prefer the combined reads.** `read_record` returns the header, the listed screen tabs, and bounded grid rows in one call. `diagnose_screen` returns context, errors, operation state, versions, and optionally Trace. `wait_for` waits for a field value, a dialog, a row count, or an idle screen. Use `max_bytes` on a read when the answer must stay small.
9. **Analyze without changing.** `set_tab_mode(tab_id, "read_only")` makes the tab refuse every edit, save, and changing command for the rest of the backend run. Use it at the start of an analysis. `get_evidence` returns what the session saw, for citing.
10. **Do not conclude from an unsettled page.** Zero rows, an empty field, or an unchanged value right after navigation, an action, or a save can precede the data. A result with `settling`, `rows: null`, `empty_confirmed: false`, or `unknown` is not an answer. Wait with `wait_for` (`grid_rows`, `field_value`, `idle`) or read again, then conclude. Treat a grid as empty only when it shows its empty marker or two reads agree after `wait_for(idle)`.
11. **Use the fallback before giving up.** When a specialized tool cannot act and its error names a `fallback`, call `read_visible` and `press_control` in the same scope. Both keep the record, policy, and read-only guards.
12. **Respect the boundary.** If a tool answers `action_not_supported`, `action_restricted`, or is missing and the fallback cannot verify the target and result either, stop and report the gap. Do not look for another browser channel to do the same thing.
13. **Never start the interactive part on your own.** Call site tools only on an explicit user request or after the user accepts an offer. Never start the backend or Chrome. When a live check would help, offer it as described in [offering](references/offering.md).

## Where to read more

- [Result states and the action for each](references/results.md)
- [Controls: standard path and fallback](references/controls.md)
- [Operations, cold loads, Trace, long-running work, feature switches](references/operations.md)
- [Contextual Help](references/help.md)
- [When to stop and ask](references/escalation.md)
- [Localization and rights](references/localization.md)
- [Navigation patterns](references/navigation.md)
- [Offering a live check (never start it unasked)](references/offering.md)
- [Behavior checks for this skill](references/checks.md)

## Acumatica concepts that apply everywhere

- A screen is identified by a ScreenID. A form with record navigation has a key made of its leading header fields. A new card shows `<NEW>` until the first save generates the key.
- Selecting a lookup value or changing a field can change dependent fields and can open a confirmation dialog. Read `changed_fields` and `dialog_detail` before continuing.
- An entry form is often reached through its Primary List, a Generic Inquiry with its own ScreenID. See [navigation patterns](references/navigation.md).
- Form and grid toolbars are separate scopes. A command can sit in the toolbar's More menu. Name the command by its technical name or exact caption.
- The first load after Chrome starts, after sign-in, or on first use of a tab or selector can be slow. Wait for the next control you need, not for the page.
- A long-running operation is observed through `get_operation_status`. Its completion banner is evidence. Confirm the business effect in the affected record.
- Sign-in: `sign_in_demo(tab_id)` with no profile uses the operator's default training profile, and only on the site bound to that profile. When the task gives a login for a test stand (for example in a support request), open the site first and call `sign_in_demo(tab_id, username=..., password=..., tenant=...)`. Use it only for the stand the task names, never for a production site, and never repeat the password in a reply or a note. SSO, MFA, or a forced password change is manual. Report it and wait.
- Visible labels depend on localization and user rights. A screen or command can be absent for the signed-in role. Report that instead of working around it.

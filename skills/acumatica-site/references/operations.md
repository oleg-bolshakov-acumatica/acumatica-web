# Operation follow-up

Choose a postcondition before starting a command. Examples include the persistent status of a specific record, a value in a grid row on a related tab, or a feature checkbox on a validated feature set. Prefer `expect` on `invoke_action` or a targeted read to a full inspection.

## Cold loads and readiness

The first request after Chrome startup, sign-in, or a period of inactivity can take longer. A form, section, selector, or inquiry can also load its data on first use while the shell and toolbar are already visible. Reuse the authenticated tab and expect later calls to benefit from a warm session. Treat a fast prior call as one sample.

- If `open_site` returns `site_unconfirmed`, keep its tab ID and check the same tab for the login form or signed-in site. For `screen_loading` or provisional navigation, recheck the same tab for the expected ScreenID and the control, record key, or grid needed next.
- A ready shell, blank key, or empty initial grid can precede data binding. For a known record, wait for the exact key. For a selector or filtered grid, wait for rows, a completed search, or an explicit empty state. A bounded read that covers rendered rows establishes only what was visible.
- Use the first conclusive result to proceed. Start with short bounded observations, then allow longer gaps when a cold load or LongRun is still progressing. A pending action calls for a read of its expected result before any retry. Follow a single operation through to its business result or a concrete blocker.

## Status, diagnostics, and version

- Check `operation.observations` in the command result. When a new LongRun is in progress, call `get_operation_status` on the originating tab with `after=operation.observation_id` and a short `wait_ms`. Continue with each returned observation ID until the operation completes, fails, or reaches a concrete blocker. Timer ticks leave the observation ID unchanged. If the banner disappears or the screen changes, read the originating record and use Trace when the result remains unclear.
- Report a failed operation or a new error notification as soon as it is observed. Use the displayed message to identify the blocker. If the command was dispatched and its result is unknown, check `get_operation_status` before deciding whether a follow-up record read or Trace is needed. When the first check returns `no_observation` and the command still has pending client work, pass the returned observation ID with a bounded wait to catch a late start.
- Check `dispatch` in a command result for the click and same-tab requests observed after it. Use the requested field value, grid change, validation, or dialog as evidence of the outcome. Use `wait_for(dialog_open)` if the intended dialog opens late. When the result includes `pending_client_work`, inspect the original context before another command.
- Check `opened_tabs` in the action and status results for a linked destination. Verify its screen and record before acting there. For `window_requested_unconfirmed`, preserve the original operation outcome and use the originating record's verified related-record link when available.
- For a command that leaves the same tab on another record, check `destination` and `origin_key` in `get_operation_status`. Verify the destination key and use its `record_ref` for the next operation. If status does not establish a destination, verify it with a targeted read.
- Verify the expected result when the operation reports completion or a warning. A missing banner can also mean it was dismissed. Re-read the expected record before repeating a command whose outcome is uncertain.
- Check the `errors` and `warnings` from `diagnose_screen`. For grid validation, use the rendered grid, column, and row information to locate the affected line. Use its visible tooltip or Trace if the available text is incomplete.
- Use `read_trace` from the originating screen when the visible validation message is insufficient or the user requests it. Inspect the returned request list, use `request_index` to choose a relevant request, and read stack frames only when useful. Compare time, screen, operation, and symptoms. If MCP cannot read the Trace view, report the observed state. When Trace is needed to continue, ask the user for the relevant entries from Settings → Trace.
- Use `get_site_info` for build and database version. Pass `source="about"` when the displayed application build is specifically relevant.

## Recover a covered screen

Read `overlays` from `read_visible` or `diagnose_screen`. For an observed dismissible popup, use `press_control(role="popup", label=<popup ref>)` with the original screen or record reference. Verify closure before using the parent dialog's Cancel or another control. Use the dialog's own explicit reply for a business confirmation.

When the user authorizes discarding the current changes, use the rendered Cancel or pass `refresh=true`, `discard_changes=true`, and the verified current `record_ref` to `open_screen`. For a screen without a record, pass its shared `ref` as `screen_ref`. For a stuck rendered dialog, add the current `ref.dialog_ref` as `abandon_dialog_ref`. A successful reload confirms discard of local UI changes. Check the previous operation and affected record when `previous_outcome` is unknown. A callback can have changed the server record before the reload.

For `dialog_kind: "native"` with a `beforeunload` prompt, use `recovery_record_ref` for an authorized guarded discard when it matches the intended record. The backend first stays on the originating page and verifies its record before requesting the reload. For `dialog_kind: "rendered"`, read the dialog's own message and use its applicable guarded reply. A separate tab can support a reread while the originating draft or operation awaits recovery.

After one safe recovery attempt, use a fresh observation to choose the next action. When there is no verified exit, report the tab, active scope, and unsaved draft, then obtain the user's decision before discarding it.

## Enable or disable a feature

Open **Enable/Disable Features** and verify the intended site, the exact feature, and its activation state. Use **Modify**, set or clear the requested checkbox, and inspect dependency or licensing messages and changes to other features before using **Enable** to apply the selected set. If applying would also change a feature outside the user's request, obtain that decision first. Reopen or refresh the form to verify the active state and check the affected workspace or screen when it matters to the task. [Enable/Disable Features](https://beacon.acumatica.com/r/Form-Reference-Guide/Common-Settings-Forms/Enable/Disable-Features)

## Reading before the page has settled

A read taken right after navigation, an action, a save, or a refresh can precede the data. Typical signs: a grid with zero rows and no empty marker, a field that still holds its old value, a total that has not changed, a status that has not moved.

1. Name the evidence that proves the final state: the empty marker for "no rows", the expected value for a field, the new status.
2. If the tool reports `settling`, `rows: null`, `empty_confirmed: false`, or `unknown`, wait with `wait_for` (`grid_rows`, `field_value`, `idle`) and read again.
3. Conclude "empty" or "unchanged" only after the proving evidence appears, or after two reads separated by `wait_for(idle)` agree.
4. Report what was observed and when, not only the conclusion.

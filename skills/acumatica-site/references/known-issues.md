# Version-specific Web MCP limits

## Save and Delete follow-up

Verify the installed catalog when using the updated Delete contract. A grid can expose its Delete command while the available rows cannot prove its effective selection. Use the exact row target and follow the reported selection or coverage reason. With a visible confirmation, verify the intended record and operation before answering it.

After Save, reload can return the form to its first tab. Use the reported `section_path` where available to verify unconfirmed edits. A row without an observed model identity or business key needs a scoped read that can identify the intended row reliably.

## Open checks in 0.6.8

| Finding | Recovery |
| --- | --- |
| A completed processing dialog can remain open after Close (D6). | Check the counters, messages, and affected record before any further reply. If it stays open, report the operation outcome and ask for help with the specific dialog. |
| An in-page Confirm Action prompt may be reported as a native leave prompt (D16). | Read the visible prompt and its owning scope. Use a scoped dialog reply only when the prompt and button are verified. If the tools still cannot act on it, ask the operator to resolve that prompt and verify its effect. |

## Limits in 0.6.4

These mitigations apply to the released 0.6.4 catalog. Use the actual tool descriptions and results for a newer installation. Retire a mitigation after the replacement path is delivered and verified.

| Finding | Evidence | Recovery |
| --- | --- | --- |
| N18 and N29 | A background tab refuses input or shell search fails to acquire focus. | Keep one write tab active. Use a separate verified tab for menu search after a focus failure. Check the original form for unsaved changes. |
| N13 and N41 | A displayed mask or incomplete composite key prevents verified record identity. | Read the keyed screen once after it settles. Report the unresolved identity if the reference still lacks a component. |
| N25 and N28 | Read-only refuses a navigation method, or a child opens as writable. | Use an existing verified record link or grid row. Set the child to read-only immediately for analysis. |
| N26 and N36 | A page or window is incomplete even when the tool reports the end. | Check the start position and total. Use the owning grid's observed first-page command or exact search. State the actual range covered. |
| F3, F4, N7, N21 and N37 | An owned dialog or popup remains open after a reply. | Check the original operation and its scope. Use a verified direct dismissal only when it is safe. Report an unresolved draft and get authorization for any recovery that discards it. |
| N39 | Another tab changed a record and Save completion does not establish persistence of an edit. | Verify the persisted field or cell on the expected record. |
| N23 and N38 | Help stays pending or idle is reported while a long operation is visible. | Follow the original Help request within a short budget. Track long work with `get_operation_status` and check its effect on the originating record. |

## Limits in 0.6.5

These limits are based on the S6 remediation and follow-up checks on QA build 27.150.0017. Use the actual tool results for the current site and record.

| Finding | Evidence | Recovery |
| --- | --- | --- |
| N13 through a Primary List | Some list links reach a card with a padded key and insufficient identity evidence. | Wait with `wait_for(field_value)` on the key once. If identity stays unresolved, use a verified record address with the exact key or another rendered navigation control. Keep analysis tabs read-only. |
| Cold navigation | First arrival and reload on a heavy screen can take several seconds after the shell appears. | Wait for the exact key, control, or grid rather than reopening the screen. |
| Save verification | `save_record` can need a full reload to verify tracked edits. The call budget or a pending UI operation can defer that read. | Group edits and save once. If completion was observed, verify all affected values on the same record before another Save. |
| M11 | A grid totals row can be returned as a data row when the UI exposes no recognizable summary marker. | Use an observed summary marker or report the count as uncertain. An empty key alone also occurs on draft rows. Identify a grid by its `name` and `container`. |
| N25 | Read-only tabs refuse `set_field` on a key, so a record cannot be opened by typing its key. | Use the URL key through `open_site`, a verified grid link, or `open_record`. |

# When to stop and ask

These situations occur on every screen. Stop, state what was observed, and ask the user. Do not choose for them.

| Situation | What to report | Why |
| --- | --- | --- |
| `unsaved_changes` or a dirty form before navigation | The record and what changed | Navigation can discard edits. Saving them is the user's decision. |
| A dialog the task did not predict | `dialog_detail`: the message and the buttons | A button can confirm a change that reaches beyond the task. |
| `action_restricted` or `read_only_tab` | The command or edit that was refused | The operator set the limit. Do not look for another channel. |
| `access_denied`, a missing screen or command | The ScreenID or command and the signed-in role | The role may lack the right. A different role is the user's decision. |
| SSO, MFA, a forced password change | The state of the sign-in | Credentials are entered by the person. |
| `unknown` outcome of a write | The last observed values | Repeating a write can duplicate it. Read first, then ask when the read is unclear. |
| Several records or controls match | The candidates | A guess can edit the wrong record. |
| The tenant, company, or branch differs from the task | The expected and observed context | A write in the wrong context is hard to undo. |

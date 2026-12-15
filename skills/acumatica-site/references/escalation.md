# When to stop and ask

These situations occur on every screen. Stop, state what was observed, and ask the user. Do not choose for them.

## Manual handoff after MCP fallbacks

Use only the specialized tool and documented MCP fallbacks for agent-operated browser actions. Stop when the applicable paths cannot complete or verify the operation. Repeat a rejected preflight at most once after an observation shows that its blocker cleared. Keep the affected record or dialog available for the user.

Ask the user for one specific manual step. Include the site, screen, record, relevant control, and expected result when known. Briefly say what blocked the MCP paths. Ask the user to confirm the outcome or share the visible error. When a dispatched write has an unknown outcome, the manual step is to check the existing record or operation first. Site permissions and operator restrictions still apply. Resume from a fresh read of the same context and use its current references.

| Situation | What to report | Why |
| --- | --- | --- |
| `unsaved_changes` or a dirty form before navigation | The record and what changed | Navigation can discard edits. Saving them is the user's decision. |
| A dialog the task did not predict | `dialog_detail`: the message and the buttons | A button can confirm a change that reaches beyond the task. |
| `action_restricted` or `read_only_tab` | The command or edit that was refused | The operator set the limit. Do not look for another channel. |
| `access_denied`, a missing screen or command | The ScreenID or command and the signed-in role | The role may lack the right. A different role is the user's decision. |
| SSO, MFA, a forced password change | The state of the sign-in | Credentials are entered by the person. |
| `unknown` outcome of a write | The last observed values | Repeating a write can duplicate it. Read first, then ask when the read is unclear. |
| Several records or controls match | The candidates | A guess can edit the wrong record. |
| The specialized tool and its applicable MCP fallbacks are exhausted | The blocked step, last observed state, and the exact operation the user can perform manually | A focused handoff avoids repeated calls and preserves the user's task context. |
| The tenant, company, or branch differs from the task | The expected and observed context | A write in the wrong context is hard to undo. |
| A site prerequisite is missing or its availability is uncertain | The feature, setup, role, or condition that could be verified | Changes to shared setup require the user's authorization. |
| A dialog reply is pending and no safe dismissal is verified | The dialog, originating operation, and any unsaved changes | Abandoning the UI cannot establish whether the server already applied the command. |

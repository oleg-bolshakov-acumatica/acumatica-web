# Acumatica interaction skills

The [initial acumatica-site skill](../../skills/acumatica-site/SKILL.md) is maintained in this repository for interactive work with a live Acumatica ERP site. Keep its entry point small. It selects a workflow, verifies the site and tab, and names the evidence needed to finish. Load references only for the task at hand. Package the same instructions for Codex and Claude Code during deployment. Split out a separate skill when a distinct class of requests warrants independent discovery.

## Initial workflow references

| Reference | When to load | Decisions and evidence |
| --- | --- | --- |
| [Standard controls and fallbacks](../../skills/acumatica-site/references/controls.md) | Navigating, opening menus, using forms and grids, or handling a missing control. | Follow the standard interaction first. Use a scoped general fallback for the same target, then verify the result. |
| [Operation follow-up](../../skills/acumatica-site/references/operations.md) | Monitoring an operation, investigating Trace or version evidence, or changing a feature. | Set the completion condition. Use application feedback and a business read. Check dependencies and the final activation state for feature changes. |
| [Contextual Help](../../skills/acumatica-site/references/help.md) | Understanding an unfamiliar form, action, field, or eligibility rule. | Read the matching section from the current form's Help and reconcile the documentation with the controls available in the active session. |

Use the common reference for menus and controls across product areas. The base skill holds general Acumatica and Modern UI practice only, plus the feature-enablement screen. Procedures for a business area or a task class, such as support-request analysis, belong to applied skills built on top of it, outside this project (see the [concept](concept.md)). Let the MCP adapter resolve rendered control identifiers across screens.

Account for [cold loads and readiness](../../skills/acumatica-site/references/operations.md#cold-loads-and-readiness) when starting Chrome, signing in, or opening a control for the first time. Keep decisions about [search scope and business-key verification](../../skills/acumatica-site/references/controls.md#search-in-selectors-and-grids) in the skill. Let the adapter observe when search results become available.

## Run and monitor an operation

1. Determine the expected result from the user request. Choose a cheap check such as an updated status on the same record, an invoice reference under the project, or an exact feature's validated activation state. Preserve the originating tab and business context.
2. Request the supported action once. Continue on the first observation that establishes the next step. For a quick action, use the immediate result or one targeted read. For a longer action, use the next status-change observation timed to the operation and the user's request. If the user asks to monitor through completion, keep ownership and check progress until the expected result or a concrete blocker. Increase the observation interval when a running state is stable.
3. Use a completed LongRun notification or processing row as evidence of what the application reported. Verify the expected business result. For a warning, examine what actually succeeded before deciding whether work remains. When the banner is absent, stale, or tied to a different action, verify the record or destination before deciding whether another action is needed.
4. Read Trace from the originating screen when the validation message is insufficient or the user requests analysis. Start with recent relevant errors or warnings and expand the matching details only as needed. Compare the time, screen, action, record context, exception, and observed effects. An explicit actionable message can already establish the cause. State when the Trace entry cannot be tied to the attempt. Use the supported Chrome UI to read only the relevant area when MCP cannot read an available entry.
5. Continue only with a recovery justified by the evidence and covered by the user's task. After an uncertain write, check the record or created document before deciding whether to repeat it. Escalate a required user decision or a genuine blocker with the observed error and current state.

As an illustration only, the demo billing case shows the split. The adapter can read the LongRun message about the inactive period and the later processed row. The skill interprets the inactive-period error, selects an authorized project-level recovery, and verifies the invoice number and amount. Reusing the user-visible workflow does not require opening the company's financial period. [Live verification evidence](../implementation/development-evidence.md)

## Enable or disable a feature

1. Find and open Enable/Disable Features (`CS100000`) by ScreenID. Read the activation state and uniquely identify the requested checkbox by feature and group. If the requested state is already active, report it.
2. Inspect license or availability messages and dependent features. Compare the current state and the intended change. Request a decision when the required change would expand the user's request or when the intended instance or feature cannot be determined. For an inspection request, finish after reading.
3. For an authorized change, use **Modify**, set or clear the requested checkbox, and inspect the resulting selection and any dependency changes before applying. Use **Enable** to apply the selected feature set, including an intended deselection. The draft's selections can differ from the live feature set while activation is pending. [Enable/Disable Features](https://beacon.acumatica.com/r/Form-Reference-Guide/Common-Settings-Forms/Enable/Disable-Features)
4. Verify the active state and the requested checkbox after reloading or reopening the form. When the task depends on a visible workspace or form, verify that effect and refresh dependent screen discovery. Report any observed cascading change and the final activation state. [Product features and activation](https://beacon.acumatica.com/r/Implementation-Guide/Preparing-an-Instance-for-Implementation/Preparing-an-Instance-Activation-and-Licensing)

## Validate and improve

- Validate skill routing and references when the corresponding tools land. Replay requests for an exact ScreenID, a clipped menu action, a successful operation, an explicit financial-period failure, an ambiguous Trace result, and a feature toggle with a dependency. Keep the feature-toggle test on a fixture or a site where that change is authorized.
- Exercise the same skill guidance in both consuming clients. Measure agent tool calls, full-screen inspections, unnecessary waits, and browser prompts. Check that the ordinary paths return the requested result with targeted evidence, and that fallback use stays limited to the step that needed it.
- Compare repeated failures across builds. Fix deterministic selectors or observation gaps in MCP. Clarify business choices or recovery guidance in the relevant skill reference. Promote a repeated sequence into code only when its input and stop conditions are stable and the live measurements show a material improvement.

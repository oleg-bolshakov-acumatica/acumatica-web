# Verification and acceptance

Apply these checks to the stages in the [implementation tasks](tasks.md). The QA login page and anonymous version endpoint have passed direct HTTP checks. Verify those results through Chrome, then capture the training tenant and rendered controls during live acceptance. [Development evidence](development-evidence.md)

## Environments and test data

| Environment | Setup and purpose |
| --- | --- |
| Offline Python suite | Run `python -m unittest discover` from the project root. Supply loopback peers, canned frames and responses, synthetic business keys, and sanitized DOM fixtures. |
| Local Chrome integration | Start the backend with `python -m acumatica_proxy`. Serve fixture pages locally and load the shipped DOM helpers in installed Chrome to test the actual browser behavior. Exercise existing and managed profiles. |
| Consumer workspaces | Register `python -m acumatica_mcp` in the Codex and Claude project configs. Record client and Python versions, sandbox settings relevant to loopback, and whether the backend and facade accounts differ. Use one backend for both clients. |
| Anonymous QA instance | Open `http://bel-hyp-qa-065.int.adds.acumatica.com:30257/Frames/Login.aspx?ReturnUrl=%2f`. Expect the base `http://bel-hyp-qa-065.int.adds.acumatica.com:30257/`. Observe the actual response from `/entity` and record the build and database version or the precise fallback. |
| Training tenant | Select the configured URL, tenant, company, branch, standard form, GI, customized form, and a disposable or reversible edit. Use distinct test records or restore the original value between clients. Choose an SSO-enabled instance for the manual continuation check. |

## Automated coverage

| Stage | Case | Expected observation |
| --- | --- | --- |
| 1 | Launch facade as a subprocess with backend stopped, request discovery, start backend, invoke again | Clean JSON-RPC on stdout. Discovery succeeds immediately. The same facade later reaches the correct backend. |
| 1 | Replay captured client exchanges, malformed frames, duplicate outstanding IDs, unsupported revisions, and cancellation | Version-appropriate responses. Affected request is identifiable. Unrelated requests complete. |
| 1 | Wrong token, conflicting service on port, incompatible contract, malformed or oversized invoke body | Bounded diagnostic distinguishes failures. Rejected calls have zero browser side effects. |
| 2 | Valid and invalid upgrade, split frames, masked client frames, ping during fragments, over-limit payload, timeout, and close during a call | Correct message assembly, limits enforced, all waiting commands settle. Out-of-order replies and interleaved tab events reach the intended session. |
| 2 | Managed profile by default, opt-in discovery of existing profiles, stale port file, pending or denied consent | Managed launch uses its dedicated data directory. Unconfirmed attachment to an unmanaged endpoint waits for an explicit retry. Accessible profiles remain usable. |
| 2 | Supplied login URL, same-origin virtual directories, encoded return URL pointing elsewhere, unrelated open tabs | Correct instance base and port. Return parameters cannot change origin. DOM probes touch candidates only. |
| 2 | Two different version values, missing property, HTML login response, blocked endpoint, cached and forced calls | Values retain their meanings. Source, check time, and unknown reason are visible. Cached reads perform zero version requests and a forced read issues one. |
| 3 | Configured default administrator profile, named U100 profile, mismatched tenant or origin, expired login, SSO, mandatory password change | Input is confined to the verified training form. Manual state preserves the tab for continuation. Check logs, responses, and fixtures for credential leakage using a synthetic marker. |
| 3–4 | Duplicate captions, translated labels, nested dialogs, customized fields, redraw and closed tab | Correct technical scope or explicit ambiguity/stale state. The same fixtures yield equivalent structured results through both clients. |
| 4 | Substituted GI, zero matching rows, partial or virtualized grid, composite business key, card in a new tab | Coverage is explicit. Selection follows a unique row and reports the resulting tab and record. |
| 5 | Successful dependent-field update, rejected value, lookup with duplicate matches, navigation with dirty state | Updated values, validation, candidate list, or unsaved-changes state match the rendered result. |
| 5 | Two clients target one tab, tab changes before save, disconnect before and after dispatch, deadline while queued | Backend serializes tab actions and revalidates the record. Expired queued input is discarded. Indeterminate writes are surfaced without replay. |

## Live walkthrough

Run the full sequence once from each client in its normal workspace. Record failures against their step, including unavailable prerequisites.

1. With the backend stopped, list the facade tools. Start the backend under the chosen account, verify its health and identity, and call discovery again in the existing client. Stop and restart only the backend once to check recovery.
2. Discover an already open Acumatica tab. Call `open_site` with the supplied login URL, then `get_site_info` on the returned tab. Compare both version values with the observed anonymous JSON fields. Exercise cold launch and managed-profile reuse separately. Check that the Chrome prompt remains visible to the operator.
3. Use an existing training session or call the configured demo sign-in on its bound tenant. Separately complete a manual SSO prompt in Chrome and resume in the same tab. Record actual screen and business context.
4. Open and inspect the chosen standard form. Filter a grid and read bounded rows. Open the selected GI, follow a row by business key, and verify the resulting card. Inspect the customized form and locate its custom field through the same contract.
5. On a training record, capture its key, context, and initial value. Set a field and choose a lookup value. Observe a dependent update or validation message. Invoke save separately, refresh the screen, and read the value and record key. Exercise a stale-context attempt using the second client and verify that the unrelated record retained its original value.
6. Repeat the normal workspace startup on a clean Windows environment with standard Python and installed Chrome. Verify that paths resolve from outside the infrastructure checkout and that existing workspace MCP registrations still load.

## Performance and release evidence

Warm up one connection and record the number of measured repetitions for each client. Use the same build, dataset, grid range, and machine when comparing results. Measure elapsed time at the facade and instrument the backend by phase. Associate counts with a single request ID.

Replay the first lookup of a cold session and a lookup reached after other requests have loaded. Use a target beyond the first visible selector results and verify that the search returns its exact key. Check that an initially empty grid is treated as loading while data is pending. Open an invoice from a project's grid and select a section on the source tab while that tab is in the background. Record when one facade call ends and the next begins to measure caller idle time alongside backend waits. See the [QA billing session](qa-billing-session.md#interactive-latency) for the initial sample and observed failure modes.

For LongRun, vary the timer, message, status, and processing counters separately. Verify that a semantic change wakes the waiting call, that a timer-only change keeps the observation ID, and that navigation or a modal interrupts the original watch. Exercise the DOM polling fallback and check that another operation can acquire the same tab while a status call is waiting.

| Operation | Report |
| --- | --- |
| Warm site list, form snapshot, 50 available rows, cached versions | p50/p95 per operation and client, sample count, CDP calls, version requests, actual rows returned, and response bytes. Record a short dataset as partial coverage. |
| Cold Chrome launch and first attach | Browser start, discovery, consent wait if applicable, and CDP readiness durations. |
| Version refresh, navigation, and CommitChanges | Chrome transport time, observed Acumatica wait, response size, and outcome. |

Check that a warm inventory enumerates targets once per connected Chrome, batched reads avoid one round-trip per field or row, and cached version reads avoid Acumatica requests. Agree on numerical budgets after the first baseline.

For each live run, retain the date, stage, client and negotiated revision or per-request revision, OS, Python and Chrome versions, Acumatica build and database version, sanitized target context, scenario, expected and observed outcome, and reference to supporting evidence. Mark each scenario passed, failed, or pending with the reason. Keep the compatibility check, anonymous QA observation, authenticated training save, and benchmark results individually identifiable in the release report.

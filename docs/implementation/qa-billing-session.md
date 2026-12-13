# QA project billing workflow session

## Scope and completion criteria

On 2026-12-13, start from closed Chrome and use the independently running Acumatica Site MCP against the supplied QA instance. Create one new project from an observed template, activate the project and its tasks, prepare a progress billing amount, run billing, and release the documents generated for this project. Verify the project and its documents in Acumatica.

The session used a training login on the single-tenant QA installation. The project is in company Revision Two Products, branch Products Wholesale. The Modern UI application build and database version were both `27.150.0017.0158`.

## Result

| Item | Observed result |
| --- | --- |
| Project | `PR00000032` on `PM301000`, persisted as Active with description `MCP QA workflow 2026-12-13 billing and release` |
| Template and customer | `BUDFCSTEX` and `AACUSTOMER` |
| Tasks | `IMPLEMENT`, `PLANNING`, `PM`, `REVENUE`, `SECURITY`, and `SOLDEV` all Active after refresh |
| Billing setup | On Demand, rule `FIXEDPRICE`, business date December 13, 2026. The template creates AR invoices and leaves automatic AR release disabled. |
| Revenue budget | `REVENUE` task and account group, `Monthly Billing` line. The revised budget was 96,000.00 USD. The amount to invoice was set and saved at 100.00 USD. |
| Billing output | One AR invoice, `AR016556`, for 100.00 USD. The unfiltered project invoice grid showed one rendered row, no pager, and no vertical overflow. Its Pro Forma Reference Nbr. was blank. |
| Release | The invoice changed from Balanced to Open on `AR301000`. The Financial tab showed post period `12-2026` and GL batch `AR017904`. The project's invoice grid showed the same invoice and Open status after refresh. |

## Observations during the run

- The first `open_site` from the existing facade launched managed Chrome in about 5.9 s. The response was `site_unconfirmed`. A later `list_sites` recognized the same tab, reported `login_required`, and returned a connected managed Chrome instance. No Chrome consent was needed.
- The signed-out version check used `/entity`. The running backend returned `training_profile_missing` for `sign_in_demo`. A call to the existing training adapter with a profile supplied in memory signed in in about 3.3 s. The backend configuration was left as supplied by the operator.
- The project smoke helper stopped at the customer selector. It reported the requested key absent on its first attempt. The same dialog later rendered `AACUSTOMER` as its first row. A verified click in the existing dialog continued the same draft. Template selection and its confirmation completed through MCP. The early lookup failure provides a replay case for asynchronously populated rows.
- The Billing Period field appeared editable in the snapshot, but `set_field` rejected it as unavailable or covered even after scrolling. The rendered `edBilling-Type` dropdown used a hidden display input and a separate clickable opener. Selecting the visible On Demand option worked and was verified before saving.
- The first project save returned `save_unconfirmed` after 7.2 s. The next snapshot showed the generated key, disabled Save, expected fields, and no errors. Refresh initially returned `ready` with an empty record key after about 7.0 s. A follow-up snapshot showed the same persisted project. The run issued a single creation Save.
- MCP reported an observed transition for project activation in 2.26 s and task activation in 1.83 s. The workflow verified the project status and the six task rows separately. Task Save took 2.24 s. The budget cell update and Save took 2.06 s and 2.40 s respectively and were verified against the exact row.
- Billing and Release were dispatched once each through scoped Chrome input against the verified QA project and invoice. MCP read the LongRun state and the resulting records. The billing timer was still showing execution at seven seconds. The release timer was observed at four seconds before the completion banner and Open status. These samples bracket observations and are insufficient to establish exact server processing durations.
- Opening the invoice link returned `screen_loading` for the newly opened `AR301000` tab after 6.1 s. The next snapshot exposed the invoice identity and project fields. The project tab became a background tab. During final verification, one screen-tab selection was rejected as unavailable and another timed out without a confirmed selection. After bringing the project tab to the foreground through CDP, both Tasks and Invoices were selected and verified in a single 3.0 s shell invocation. This sequence supports testing focus as a prerequisite for CDP input.

## Interactive latency

The table measures ten warm sequential calls per tool through one stdio facade with Chrome and the backend already connected. Timings are end to end at the caller. Sizes refer to the compact UTF-8 result payload. With ten samples, the nearest-rank p95 is the largest sample. This is a QA baseline for one session. The grid contained one row.

| Call | p50 | p95 | Median result |
| --- | ---: | ---: | ---: |
| `list_sites` | 34.3 ms | 47.0 ms | 1,254 B |
| Project `inspect_screen` | 101.6 ms | 110.4 ms | 11,058 B |
| `read_grid` for project invoices | 153.2 ms | 182.5 ms | 3,172 B |
| `get_site_info` with cached versions | 36.6 ms | 43.1 ms | 562 B |

Starting and negotiating a fresh stdio facade for the measurement took 360 ms. The interactive run also incurred time between separate shell invocations and fallback diagnosis. Per-step idle gaps and backend CDP timings were not collected systematically, so the run cannot assign exact shares to Acumatica, the adapter, and the caller.

### Changes to reduce pauses

| Priority | Observed cost | MCP change | Skill or acceptance check |
| --- | --- | --- | --- |
| 1 | The 7.2 s Save wait missed the generated key seen on the next read, and refresh could report a blank form as ready. | Preserve draft identity across compatible rerenders. Treat generated key, expected site and context, completion evidence, and settled input as the create postcondition. Give refresh and record-link opening separate DOM-ready and record-ready states. | Wait for the expected key after a dispatch or provisional refresh. Verify uncertain writes without repeating them. Replay a generated key arriving just before and just after the wait boundary. |
| 1 | A background-tab click used a full selection wait without confirming a transition. | Acquire the foreground for validated input when the target is hidden or loses focus, then resolve and hit-test the control again. Keep reads independent of foreground. Before any retry, check whether the first input took effect. | Open a linked invoice, return to its source project, and select Invoices on the first attempt. Include a case with two active MCP clients. |
| 1 | Cold selector contents caused a false missing-key result and a manual fallback. | Within the exact lookup dialog, observe row arrival, filter completion, or an explicit empty state. Distinguish loading, unavailable, and a completed search with no exact key. Resolve the visible dropdown opener separately from hidden display inputs. | Try the exact standard selector first, then use a scoped search, visible choice, or keyboard fallback and verify the same value. Replay both late customer rows and the Billing Period dropdown. |
| 2 | Initial launch and invoice navigation returned provisional states. Several steps required separate discoveries of the same tab or record. | Retain the tab and opener correlation. Return explicit loading progress and reuse the exact tab when rechecking. Sample small DOM predicates while waiting. Build the full snapshot once when the caller needs it. | Reuse the returned tab ID and verified results from earlier calls. Use targeted reads when the next decision needs more evidence. Keep the client connection open and individual actions independently callable. |
| 2 | LongRun genuinely took several seconds. Repeated blind actions or full screen reads would add work. | Keep `after` and a bounded wait on a semantic status change. Wake on relevant Chrome signals when available and keep short DOM polling as fallback. Capture stage timings for input dispatch, UI/network settlement, verified record, and wait expiry. | Start status observation immediately after an action. Use short bounded waits initially and continue while the status progresses. Inspect Trace on a failure or a stalled operation. Verify billing in the invoice grid and release on the exact invoice. |

The current UI wait already polls every 75–300 ms. Shorten the gap by choosing a predicate that becomes true as soon as the target is usable and by stopping sooner on a terminal state. Shortening all timeout ceilings would make cold page loads and real LongRun operations less reliable. In the next replay, record separate timestamps for the end of one call and the start of the next, plus Chrome CDP call counts and the operation timings from the backend. Compare the same workflow and build.

### Managed Chrome prompts

The active managed profile had no explicit values for the password-saving, address-autofill, or card-autofill preferences. Disable those features by default in the dedicated managed profile when the backend starts Chrome. Standard Chrome and profiles attached through discovery remain under operator control. Use profile-local preferences and validate their effective values against the installed Chrome build. Verify a fresh profile and a previously used managed profile, including site sign-in, a test address form, and reconnection without extra Chrome consent.

- [Chromium password manager preferences](https://chromium.googlesource.com/chromium/src/+/HEAD/components/password_manager/core/common/password_manager_pref_names.h)
- [Chromium Autofill preferences](https://chromium.googlesource.com/chromium/src/+/HEAD/components/autofill/core/common/autofill_prefs.h)

## First improvement pass

- The skill now explains cold and warm loads, tab reuse, searching within a selector, quick search and column conditions in grids, and confirmation by exact key. It uses the first conclusive observation and keeps a scoped visible-UI fallback.
- The adapter waits for rendered selector rows or explicit empty results, searches within the same dialog, and resolves visible dropdown openers with hidden value controls. Grid reads wait for a visible loading state to settle before reporting coverage. The adapter preserves compatible draft state, recognizes generated project keys after Save, and waits for the expected key after refresh. A linked AR invoice can be identified by document type and reference number. Selecting a screen tab can bring its Chrome tab to the foreground before re-resolving the control.
- With `include_metrics` enabled, backend results include applicable navigation, selector, linked-record, and Save wait durations alongside CDP call counts. Collect caller idle gaps and repeat the same workflow after deploying the updated backend to compare timing.
- Cold managed launch applies profile-local defaults for password offers and address and payment-card Autofill. The setting `allow_chrome_save_prompts` lets the operator manage those preferences in Chrome. File-level verification covered a fresh profile and a previously used named profile. The independently started Windows backend supplied the live launch check described below.
- The revised adapter ran against a loopback fixture in the already running managed Chrome. It found a template available only after searching, saved and reloaded a fixture project, verified grid quick search and the custom Billing Period control, and selected a screen section while its Chrome tab was initially hidden. A read of the original QA project and invoice confirmed the detected Billing Period editor and exact AR identity.

## LongRun follow-up

The backend uses a bounded Chrome DOM observer when a caller supplies the last observation ID and a positive wait. It samples status changes in the shell and the active same-origin frame. It keeps DOM polling as a fallback and releases the tab lock during the Chrome wait. Navigation, a native dialog, and a detached target interrupt the watch. A timer tick preserves the observation ID.

On the loopback Chrome fixture, a transition scheduled after 180 ms returned in 187.3 ms from a 1,400 ms wait. A timer-only change returned after the 320 ms wait with the refreshed timer and unchanged ID. Both calls used two CDP commands. The regression suite also covers fallback polling, redaction, and arrival on a different screen.

## QA replay after cold launch

The independent Windows backend reported version `0.2.1` before the replay. Chrome was closed at entry. The first `open_site` took 5.76 s and returned the login form without a Chrome debugging consent prompt. Both Acumatica version values were `27.150.0017.0158`. Chrome displayed its password-saving toggle as off, and the settings page returned false for the effective address and payment-card Autofill preferences. The active profile file also contained all three disabled values.

The same template, customer, billing rule, and amount produced a distinct project and invoice. The confirmed result after refreshing the project was as follows.

| Item | Observed result |
| --- | --- |
| Project | `PR00000033`, Active with all six tasks Active |
| Billing | `BUDFCSTEX`, customer `AACUSTOMER`, On Demand, 100.00 USD on the `REVENUE` line |
| Billing output | One AR invoice, `AR016557`, dated December 13, 2026, for 100.00 USD |
| Release | AR invoice `Open`, post period `12-2026`, GL batch `AR017905`. The unfiltered project invoice grid showed the same invoice after refresh. |
| LongRun | The billed and released states were observed at 9.57 s and 8.09 s from the corresponding dispatch, respectively. Both operations showed execution and completion through MCP. |

### Timing and recovery

The replay logged 85 calls during the QA workflow. For the 70 adjacent calls with a gap under one second, the median gap was 4.0 ms and the largest was 170.9 ms. Fourteen larger gaps included interactive diagnosis, authentication outside the MCP facade, and setup between steps. This grouping describes the caller and tool sequence without assigning every pause to Acumatica or the adapter.

| Warm call | Baseline p50 | Replay p50 | Replay p95 |
| --- | ---: | ---: | ---: |
| `list_sites` | 34.3 ms | 45.2 ms | 47.8 ms |
| `inspect_screen` | 101.6 ms | 103.6 ms | 146.2 ms |
| `read_grid` for one invoice row | 153.2 ms | 155.1 ms | 215.9 ms |
| Cached `get_site_info` | 36.6 ms | 45.2 ms | 49.5 ms |

The warm samples used ten calls per tool through one stdio session. Form and grid medians were close to the prior baseline. The largest exposed delays still came from cold navigation, operation processing, and the diagnosis of first-use UI states.

The sign-in adapter briefly reported a manual state after submitting the login form. The next facade discovery observed the signed-in session and the expected company and branch. The browser rendered the draft key as `<NEW>_____` before an edit and `<NEW>` afterwards. The customer edit committed, and the change in the rendered key left its first confirmation uncertain. The template picker briefly exposed neither the exact row nor a usable search point. The exact template was selected by reopening the observation of the same dialog. The first Save returned uncertain, after which the project key was visible and persisted on refresh. The linked invoice tab also needed a separate read before its key was visible. A project screen section was briefly covered after refresh and became actionable on the next read.

### Fixes from the live replay

Version `0.2.2` treats the underscore-padded draft placeholder as the same record key during guard checks. It gives the same selector a short window to render an exact row or a usable search control. A verified generated key can confirm Save while unrelated requests remain active, and a final observation can reconcile a Save without redispatching it. Refresh tolerates a transient CDP read timeout. Screen-section selection briefly rechecks a known covered control.

A separate loopback backend and stdio facade ran `0.2.2` in the active managed Chrome against the synthetic form. The draft kept the same identity across the mask change, the delayed search selected its exact key, and Save returned `saved` with generated ID `PR0001`. Refresh verified the same fixture record. The full regression command ran 43 tests, with 40 passed and three separate Chrome-launch checks skipped.

After the operator restarted the independent backend, `/health` reported `0.2.2` and the facade rediscovered the existing managed Chrome session. MCP read project `PR00000033` as Active and found invoice `AR016557` in its Invoices grid for 100.00 USD in Open status. The invoice form showed the same project and GL batch `AR017905`. A bounded LongRun check preserved the observation ID while the project screen was idle.

## References for verification

- [Project billing preparation](https://beacon.acumatica.com/r/Project-Accounting-Guide/Preparing-Projects-to-Billing/Project-Billing-Preparation-General-Information)
- [Run Project Billing](https://beacon.acumatica.com/r/Form-Reference-Guide/Projects-Forms/Run-Project-Billing)
- [AR invoice release](https://beacon.acumatica.com/r/Accounts-Receivable-Guide/Processing-AR-Invoices/AR-Invoices-Invoice-Releasing)

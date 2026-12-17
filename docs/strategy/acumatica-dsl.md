# Direction: an Acumatica interaction language over CDP

Goal set by the owner on 2026-12-17. The toolkit should become the most token-efficient way for an agent to work
interactively with any Acumatica site: an Acumatica-specific counterpart of Playwright. It stays general for every
application screen (see the [concept](concept.md)), and it uses what Acumatica and the Chrome DevTools Protocol offer
instead of imitating a generic browser driver.

## Principles

These refine the concept's [engineering principles](concept.md#engineering-principles) 3–5 and 9 for the language.

1. **Read the application model, not DOM guesses.** Modern UI is an Aurelia application. Its screen app and control
   view models (`screenIsDirty()`, the `qp-grid` view model with rows, active row, edit mode, and editor kind) are the
   authoritative state. The backend reads them with fixed, read-only main-world readers shipped as JavaScript source
   (`acumatica_proxy/dom/page_state.js`). A reader returns only the values a decision needs. DOM structure remains the
   way to locate and click controls and the fallback when a model is absent.
2. **Act as the user does.** Input goes through CDP `Input.*` events with Modern UI's own keyboard semantics: Tab
   commits a cell, Ctrl+Enter ends grid editing, Escape cancels row changes and is never used to close an editor. The
   backend never writes to a view model. Focus emulation keeps the page behaving as focused while the window is in the
   background.
3. **Wait for signals, not time.** Completion is the application's own signal: dirty cleared, key assigned, busy
   service idle, LongRun finished, row committed. A fixed sleep is a defect.
4. **Stable references.** A control is addressed by view and name, a grid row by its business key or model identity
   when available, and a dialog by its rendered reference. A row index belongs to the current grid window.
5. **Pay only for what the next step needs.** Results are compact deltas with one shared reference. Detail comes
   from a narrower read.

## Language shape

Today each MCP tool is one verb: `set_field`, `set_grid_cell`, `invoke_action`, `save_record`, `wait_for`. Each verb
verifies its own observable result. The next step, after the verbs are reliable on live sites, is a composed request:
an ordered list of verbs with expectations, run by the backend in one call and stopped at the first unmet
expectation. It returns the step results that matter and the state where it stopped. This keeps the round trips and
tokens of a long form entry close to those of a single call. The composed request is a contract change and is
reviewed against the [project contract](../../AGENTS.md) before it ships. It must not encode business steps: the
agent composes the verbs, the backend only executes and verifies them.

## How current work feeds the language

The 0.6.8 remediation ([register](../implementation/0.6.8-live-remediation.md)) builds the primitives: application
dirty state (M1), focus emulation (M3), grid key semantics (M4, M5), and model row identity (M8). Each verified
mechanism is recorded there with its live evidence before it becomes a primitive.

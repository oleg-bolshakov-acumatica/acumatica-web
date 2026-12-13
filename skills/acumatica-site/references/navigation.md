# Navigation patterns

- **Form or list.** A screen can open as a keyed form (record navigation, Insert, Save) or as a list. A list shows many records in a grid. `open_screen` returns `form: "blank"` for a keyed form without a record. Open a record from the list with `open_record`, or create one with `new_record`.
- **Primary List.** Many entry forms are opened from a standard Generic Inquiry called the Primary List. Its ScreenID is the form's ScreenID with the last two characters replaced by `PL` (a form `XX305500` has the list `XX3055PL`). Searching the menu by name, or opening the form's menu entry, can land on the list. The list is a grid of the form's records:
  - It has its own ScreenID. Read `screen_id` from the result and do not assume the form's.
  - Its toolbar has `insert` (new record), a row link that opens a record, `refresh`, `Cancel`, and filter and export commands. `new_record` presses `insert`. The result then reports the form's ScreenID, and from then on the form's refs apply.
  - To open an existing record, filter the grid (`filter_grid`, quick search or a column) and call `open_record` with the exact business key of the row. The key column is the form's key as rendered in the list (for example `RefNbr`).
  - An empty list is a valid result: report `rows: 0` and the coverage.
  - Opening the form's ScreenID directly with `open_screen` can also land on the list or on a blank form. Check `screen_kind` and `form` in the result.
- **Generic Inquiry in place of a form.** A Generic Inquiry is a grid. It has no key or Save. Filter it and read rows. Open a row's link with `open_record` when the row has one.
- **Record links open a tab.** A row link can open the record in a new browser tab. The result carries the `tab_id` of the opened tab. Continue in that tab.
- **Screen tabs.** Only the active tab's fields and grids are rendered. Select the tab before reading what it holds, or use `read_record` with the tab names.
- **Reference after navigation.** A control reference holds the record key. After the record changes, take a new `ref` from `inspect_screen` or the last result.
- **Dialogs and selectors.** A lookup opens a selector dialog. Answer it through `select_lookup`. Another dialog needs `invoke_action(scope="dialog")`.
- **Reload.** `open_screen` with `refresh=true` reloads the current record. Use it to confirm a save.

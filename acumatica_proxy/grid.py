import asyncio
from contextlib import nullcontext
from decimal import Decimal, InvalidOperation
import re

from acumatica_contract import FILTER_OPERATORS, REFERENCE_DEFAULTS, OperationError, json_bytes
from .modern import compact, identity
from .sites import screen_id


FILTER_LABELS = {
    "equals": ("Equals", "Is Equal To", "Equal"),
    "not_equals": ("Does Not Equal", "Doesn't Equal", "Not Equal"),
    "contains": ("Contains",),
    "starts_with": ("Starts With",),
    "ends_with": ("Ends With",),
    "greater_than": ("Greater Than",),
    "greater_or_equal": ("Greater Than or Equal To", "Greater Than or Equal"),
    "less_than": ("Less Than",),
    "less_or_equal": ("Less Than or Equal To", "Less Than or Equal"),
}
ROW_BYTES = 85000


def matches_cell(observed, expected, editor):
    if editor == "check-box":
        return observed is expected
    if observed == expected:
        return True
    if editor not in {"number", "qp-number-editor"} or not observed or not expected:
        return False
    if not re.fullmatch(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", observed):
        return False
    try:
        return Decimal(observed.replace(",", "")) == Decimal(expected)
    except InvalidOperation:
        return False


class Grid:
    def __init__(self, modern, key_aliases=None):
        self.ui = modern
        self.key_aliases = {}
        if key_aliases is not None:
            if not isinstance(key_aliases, dict):
                raise ValueError("grid_key_aliases must map ScreenIDs to column-to-field mappings.")
            for screen, mapping in key_aliases.items():
                if not screen_id(screen) or not isinstance(mapping, dict) or not all(
                        isinstance(dest, str) and 1 <= len(dest) <= 256 and 1 <= len(source) <= 256
                        for source, dest in mapping.items()):
                    raise ValueError("grid_key_aliases must map ScreenIDs to column-to-field mappings.")
                self.key_aliases[screen_id(screen)] = mapping

    async def observed(self, tab, ref, *, for_write=False, allow_dialog=False):
        base = await self.ui.current_base(tab)
        before = await self.ui.snapshot(tab, base)
        self.ui.require_ready(before, allow_dialog=allow_dialog)
        dialog_ref = before.get("dialog_ref")
        if ref.get("dialog_ref") != dialog_ref or (before.get("dialog") and not dialog_ref):
            raise OperationError("stale_reference", "Inspect the active scope again and use its current grid reference.")
        guard = self.ui.guard_reference(tab, base, before, ref, for_write=for_write)
        if for_write and self.ui.observe_dialog_reply(tab, before):
            raise OperationError("dialog_reply_pending", "Observe the previous dialog command before editing its grid.")
        return base, before, {**guard, "expectedGridDialog": dialog_ref}

    async def set_grid_cell(self, tab_id, grid_ref, column, value, key=None, row_index=None, row_id=None, editor_role=None):
        self.ui.require_write(tab_id)
        boolean = type(value) is bool
        expected = value
        if not boolean:
            expected = "" if value is None else str(value).strip()
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            self.ui.require_write(tab_id, tab)
            base, before, guard = await self.observed(tab, grid_ref, for_write=True, allow_dialog=True)
            row = {"key": key or {}, "rowIndex": row_index}
            render_id = rendered_key = None

            async def read(observe_only=False, *, reconcile=False):
                return await self.ui.read(tab, base, "grid_cell", ref=grid_ref, column=column,
                                          observe_only=observe_only, editor_role=editor_role, rowId=row_id,
                                          rowRenderId=render_id, rowRenderedKey=rendered_key,
                                          reconcileRow=reconcile,
                                          **row, **guard)

            target = await read(boolean)
            self.ui.require_ready(target, allow_dialog=True)
            if target.get("matches") != 1 or not target.get("column"):
                raise OperationError("grid_cell_unresolved", "Locate the exact row and column using read_grid or filter_grid.",
                                     coverage="rendered_rows")
            column = target["column"]
            if column in (key or {}):
                raise OperationError("grid_key_edit_unsupported", "Use a field outside the row key for this grid edit.")
            checkbox = target.get("editor") == "check-box"
            if checkbox and (not boolean or editor_role):
                raise OperationError("invalid_grid_value", "Pass a boolean with no editor role for this checkbox.")
            if boolean and not checkbox:
                raise OperationError("grid_checkbox_unavailable", "This cell does not show a supported checkbox.",
                                     fallback="Use read_visible, then press_control(role=checkbox) if a unique "
                                              "visible label identifies the same cell.")
            if row_index is not None:
                render_id, rendered_key = target.get("row_render_id"), target.get("rendered_key")
                if not render_id:
                    raise OperationError("grid_cell_unresolved", "The row has no verifiable rendered identity.")
            can_reconcile = bool(rendered_key and target.get("unique_rendered_key"))
            previous_row = target.get("row_values") or {}
            if target.get("value") == expected:
                return {"tab_id": tab_id, "state": "unchanged", "value": expected}
            if checkbox and target.get("read_only"):
                raise OperationError("grid_cell_read_only", "This checkbox is read-only.")
            if not checkbox and not target.get("edit_point") and not target.get("cell_point"):
                raise OperationError("grid_cell_unavailable", "Inspect the visible cell and its edit permissions.")
            if not checkbox and not target.get("edit_point"):
                await tab.click(target["cell_point"], count=2)
                target, _ = await self.ui.wait(
                    lambda: read(True), lambda data: data.get("edit_point") or data["state"] != "ready", seconds=2)
                self.ui.require_ready(target or before, allow_dialog=True)
            editor = (target or {}).get("editor")
            if not checkbox and (not target or not target.get("edit_point") or editor not in {
                    "text", "number", "textarea", "qp-number-editor", "qp-mask-editor", "qp-datetime-edit"}):
                if target and target.get("grid_editor_open"):
                    raise OperationError("grid_editor_left_open", "Inspect the open grid editor before running another command.")
                raise OperationError("unsupported_grid_editor", "Inspect this cell's active editor in Chrome.")
            await tab.observe_network()
            target = await read(not checkbox)
            self.ui.require_ready(target, allow_dialog=True)
            witness = {name: value for name, value in previous_row.items() if name != column}
            if (target.get("matches") != 1 or target.get("column") != column or target.get("editor") != editor or
                    any((target.get("row_values") or {}).get(name) != value for name, value in witness.items())):
                raise OperationError("grid_cell_unresolved", "The row changed before editing. Read it again.")
            if checkbox and target.get("value") == expected:
                return {"tab_id": tab_id, "state": "unchanged", "value": expected}
            if checkbox and target.get("read_only"):
                raise OperationError("grid_cell_read_only", "This checkbox is read-only.")
            point = target.get("cell_point" if checkbox else "edit_point")
            if not point:
                raise OperationError("grid_cell_unavailable", "The intended cell or editor is no longer available.")

            def committed(item):
                return (item["state"] == "ready" and item.get("matches") == 1 and item.get("column") == column
                        and not (item.get("edit_point") or item.get("grid_editor_open"))
                        and matches_cell(item.get("value"), expected, editor))

            try:
                if checkbox:
                    await tab.click(point)
                else:
                    await tab.enter_text(point, expected)
                    if target.get("standard_grid_editor"):
                        # The Modern UI grid commits the row and exits its inline editor on Ctrl+Enter.
                        await tab.key("Enter", modifiers=2)
                    else:
                        await tab.key("Tab")
                result, settled = await self.ui.wait(
                    lambda: read(True, reconcile=can_reconcile),
                    lambda item: item["state"] != "ready" or item.get("errors") != before.get("errors")
                    or (not item["busy"] and not tab.network and committed(item)))
            except OperationError:
                result, settled = None, False
            output = {"tab_id": tab_id, "state": "grid_edit_unconfirmed", "outcome": "unknown"}
            if result and result.get("grid_editor_open"):
                output["editor_left_open"] = True
            if result and result.get("errors") and result["errors"] != before["errors"]:
                return {"tab_id": tab_id, "state": "validation_failed", "errors": result["errors"]}
            if settled and result and committed(result):
                if not before.get("dialog"):
                    tab.observed_dirty = before.get("record_ref")
                changed = {name: {"previous": previous_row.get(name), "value": value}
                           for name, value in (result.get("row_values") or {}).items()
                           if previous_row.get(name) != value}
                return {"tab_id": tab_id, "state": "updated", "record_ref": before.get("record_ref"),
                        "row_index": result.get("row_index"), "column": result["column"], "value": result["value"],
                        "changed_cells": changed, **({"path": "fallback"} if editor_role else {})}
            if result and result.get("dialog"):
                output["dialog"] = result["dialog"]
            return output

    async def read_once(self, tab, base, ref, guard, limit=200):
        result = await self.ui.read(tab, base, "grid_read", ref=ref, limit=limit, **guard)
        self.ui.require_ready(result, allow_dialog=True)
        if "rows" not in result:
            candidates = result.get("candidates", [])
            raise OperationError("ambiguous_grid" if len(candidates) > 1 else "grid_unavailable",
                                 "Inspect the active section and select the intended grid.", candidates=candidates)
        return result

    async def read_ready(self, tab, base, ref, guard, limit=200):
        async def sample():
            return await self.read_once(tab, base, ref, guard, limit)

        def loaded(data):
            return not data["busy"] and not tab.network

        def confirmed(data):
            # Zero rows without the grid's empty marker can be a grid that has not rendered yet.
            return loaded(data) and bool(data["rows"] or data["empty"])

        result = await sample()
        if confirmed(result):
            return result
        result, settled = await self.ui.wait(sample, confirmed, seconds=2, phase="grid_ready_ms")
        if settled:
            return result
        if result and loaded(result):
            return {**result, "unconfirmed_empty": True}
        raise OperationError("grid_loading", "The grid is still loading. Check the same grid again.")

    @staticmethod
    def filter_key(ref):
        return ref["screen_id"], identity(ref), tuple(sorted(ref.get("record_key", {}).items())), ref.get("dialog_ref")

    def observed_filters(self, tab, ref, data):
        settings = []
        if data.get("quick_filter"):
            settings.append({"operator": "contains", "value": data["quick_filter"]})
        applied = tab.active_filters.get(self.filter_key(ref), {})
        for column in data["columns"]:
            if column["filtered"]:
                previous = applied.get(column["name"])
                if previous is not None and (column["filter_value"] is None or
                                             str(previous["value"]) == column["filter_value"]):
                    settings.append({**previous, "source": "observed_application"})
                else:
                    settings.append({"column": column["name"], "value": column["filter_value"], "operator": None})
        return settings

    async def advance(self, tab, base, ref, guard, data, limit):
        scroll = data["scroll"]
        if not data["virtual"] or not scroll or not scroll["point"] or scroll["end"] or data["remaining_rendered"]:
            return None
        indices = [row["index"] for row in data["rows"]]
        await tab.scroll(scroll["point"], max(30, round(scroll["height"] * 0.6)))
        result, settled = await self.ui.wait(
            lambda: self.read_once(tab, base, ref, guard, limit),
            lambda item: not item["busy"] and not tab.network and
            (indices != [row["index"] for row in item["rows"]] or (item.get("scroll") or {}).get("end")),
            seconds=1.6,
        )
        return result if settled else None

    async def read_grid(self, tab_id, grid_ref, limit, columns=None, details=False, *, locked=False):
        tab = self.ui.tab(tab_id)
        async with nullcontext() if locked else tab.lock:
            base, _, guard = await self.observed(tab, grid_ref, allow_dialog=True)
            data = await self.read_ready(tab, base, grid_ref, guard, limit)
            known = {column["name"] for column in data["columns"]}
            if columns and not set(columns) <= known:
                raise OperationError("unknown_grid_column", "Use the grid's technical column names.",
                                     candidates=sorted(known)[:40])
            first = data
            rows, seen, size = [], set(), 0
            reason = None
            for _ in range(12):
                if (data["columns"] != first["columns"] or data["quick_filter"] != first["quick_filter"]
                        or data["total"] != first["total"]):
                    reason = "grid_changed"
                    break
                for row in data["rows"]:
                    index = row["index"]
                    if index is not None and index in seen:
                        continue
                    size += len(json_bytes(row))
                    if size > ROW_BYTES:
                        reason = "response_size_limit"
                        break
                    rows.append(row)
                    seen.add(index)
                    if len(rows) == limit:
                        break
                if reason or len(rows) == limit:
                    break
                if not data["virtual"] or any(row["index"] is None for row in data["rows"]):
                    break
                next_data = await self.advance(tab, base, grid_ref, guard, data, limit)
                if next_data is None or next_data["scroll"] == data["scroll"]:
                    break
                data = next_data
            contiguous = len(seen - {None}) == len(rows) and all(
                b == a + 1 for a, b in zip(sorted(seen - {None}), sorted(seen - {None})[1:]))
            if len(rows) == limit and (data is first or contiguous):
                coverage = "requested_range"
            elif first["paged"] and not first["virtual"] and not first["remaining_rendered"] and reason is None:
                coverage = "page"
            else:
                coverage = "rendered_rows"
            if coverage != "requested_range" and reason is None:
                reason = "end_of_grid" if data.get("empty") or data["total"] == len(rows) else "rendered_range"
            shown = [column for column in first["columns"] if not columns or column["name"] in columns]
            rows = [self.shape_row(row, columns) for row in rows]
            output = {"tab_id": tab.id, "columns": shown if details else [column["name"] for column in shown],
                      "rows": rows, "coverage": coverage, "requested_limit": limit, "total_rows": first["total"],
                      "current_filter": self.observed_filters(tab, grid_ref, first), "coverage_reason": reason}
            if first.get("unconfirmed_empty"):
                output.update(empty_confirmed=False, coverage_reason="not_confirmed_empty",
                              hint="No rows and no empty marker. The grid may not have rendered. Use "
                                   "wait_for(grid_rows) or read again before concluding it is empty.")
            return output

    @staticmethod
    def shape_row(row, columns):
        """Keep the row index, the selected cells, and the rendered key only when the grid provides one."""
        values = {name: value for name, value in row["values"].items() if not columns or name in columns}
        return {"index": row["index"], "values": values,
                **({"row_id": row["row_id"]} if row.get("row_id") else {}),
                **({"rendered_key": row["rendered_key"]} if row.get("rendered_key") else {})}

    @staticmethod
    def field_values(fields):
        """Map field names to values. A name used in more than one view is prefixed with its view."""
        counts = {}
        for field in fields:
            counts[field["name"]] = counts.get(field["name"], 0) + 1
        return {(field["view"] + "." if counts[field["name"]] > 1 and field["view"] else "") + (
            field["name"] or field["label"]): field["value"] for field in fields if field["value"] not in ("", None)}

    async def section(self, tab_id, snapshot, grid_limit, *, header):
        """Read fields and grids owned by the header or by the active screen tab."""
        fields = [field for field in snapshot["fields"] if (field.get("section_owner") is None) == header]
        grids = [grid for grid in snapshot["grids"] if (grid.get("section_owner") is None) == header]
        output = {"fields": self.field_values(fields), "grids": []}
        for grid in grids[:6]:
            reference = {**snapshot["ref"], "name": grid["name"], "view": grid["view"], "container": grid["container"]}
            try:
                data = await self.read_grid(tab_id, {**REFERENCE_DEFAULTS, **reference}, grid_limit, locked=True)
            except OperationError as error:
                output["grids"].append({"name": grid["name"], "state": error.details["code"]})
                continue
            output["grids"].append({"name": grid["name"], "label": grid["label"], **{
                key: data[key] for key in ("columns", "rows", "total_rows", "coverage", "coverage_reason",
                                          "empty_confirmed", "hint") if key in data}})
        return output

    async def read_record(self, tab_id, tabs=(), grid_limit=10):
        """Header values plus the fields and grid rows of the requested screen tabs, in one call."""
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            return await self.read_record_locked(tab_id, tabs, grid_limit)

    async def read_record_locked(self, tab_id, tabs, grid_limit):
        first = await self.ui.inspect_screen(tab_id, locked=True)
        self.ui.require_ready(first)
        if not first.get("ref"):
            raise OperationError("screen_unavailable", "Open a screen with fields before reading a record.")
        output = {"tab_id": tab_id, "state": "read", "screen": compact(first),
                  "header": await self.section(tab_id, first, grid_limit, header=True), "tabs": {}}
        if not tabs and any(item.get("section_owner") is not None for item in first["fields"] + first["grids"]):
            output["active_section"] = await self.section(tab_id, first, grid_limit, header=False)
        for name in tabs:
            try:
                selected = await self.ui.select_tab(tab_id, first["screen_id"], name, locked=True)
                if selected["state"] not in ("selected", "unchanged"):
                    output["tabs"][name] = {"state": selected["state"]}
                    continue
                snapshot = await self.ui.inspect_screen(tab_id, locked=True)
                if snapshot.get("ref") != first["ref"]:
                    output.update(state="record_context_changed", incomplete=True)
                    break
                result = await self.section(tab_id, snapshot, grid_limit, header=False)
                output["tabs"][name] = result
            except OperationError as error:
                output["tabs"][name] = {"state": error.details["code"]}
        current = await self.ui.inspect_screen(tab_id, {"kind": "tabs", "limit": 1}, locked=True)
        if current.get("ref") != first["ref"]:
            output.update(state="record_context_changed", incomplete=True)
        return output

    async def set_condition(self, tab, base, token, labels):
        target = await self.ui.read(tab, base, "filter_condition", token=token)
        point = self.ui.require_point(target, "column filter condition", allow_dialog=True)
        if target.get("native") is not None:
            entries = target["native"]
            if token not in entries:
                raise OperationError("filter_operator_unavailable", "This column does not accept that condition.")
            if target.get("selected") != token:
                await tab.choose_native(point, entries.index(token))
        else:
            await tab.click(point)
            if not target.get("direct"):
                choice, _ = await self.ui.wait(
                    lambda: self.ui.read(tab, base, "filter_choice", token=token, labels=labels),
                    lambda data: bool(data.get("point")), seconds=2.2,
                )
                if not choice or not choice.get("point"):
                    raise OperationError("filter_operator_unavailable", "Choose a supported condition in the filter dialog.")
                await tab.click(choice["point"])

    async def filter_grid(self, tab_id, grid_ref, filter):
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            column = filter.get("column")
            base, _, guard = await self.observed(tab, grid_ref, allow_dialog=column is None)
            await tab.observe_network()
            operator, value = filter["operator"], filter["value"]
            value = "" if value is None else str(value)
            if column is None:
                if operator != "contains":
                    raise OperationError("filter_column_required", "Use a column for conditions other than quick search.")
                target = await self.ui.read(tab, base, "grid_quick", ref=grid_ref, **guard)
                await tab.enter_text(self.ui.require_point(target, "grid quick search", allow_dialog=True), value)
                await tab.key("Enter")
            else:
                async def header():
                    return await self.ui.read(tab, base, "grid_header", column=column, ref=grid_ref, **guard)

                target = await header()
                if not target.get("trigger"):
                    await tab.hover(self.ui.require_point(target, "grid column header"))
                    target = await header()
                if not target.get("trigger"):
                    raise OperationError("filter_control_unavailable", "The column's filter command is unavailable.")
                column = target["column_name"]
                await tab.click(self.ui.require_point(target, "column filter command"))
                await self.set_condition(tab, base, FILTER_OPERATORS[operator], FILTER_LABELS[operator])
                editor = await self.ui.read(tab, base, "filter_value")
                await tab.enter_text(self.ui.require_point(editor, "filter value", allow_dialog=True), value)
                apply = await self.ui.read(tab, base, "filter_apply")
                await tab.click(self.ui.require_point(apply, "apply filter", allow_dialog=True))
            stable = None

            def applied(data):
                nonlocal stable
                if data["state"] != "ready" or data.get("busy") or tab.network or "rows" not in data:
                    return False
                if column is None:
                    observed = data["quick_filter"] == value
                else:
                    observed = any(item["name"] == column and item["filtered"] and
                                   item["filter_value"] in (None, value) for item in data["columns"])
                signature = (data["rows"], data["empty"], data["total"])
                done = observed and signature == stable
                stable = signature if observed else None
                return done

            result, done = await self.ui.wait(
                lambda: self.ui.read(tab, base, "grid_read", ref=grid_ref, limit=15, **guard), applied)
            if result and result["state"] in ("login_required", "unsaved_changes", "manual_dialog"):
                return result
            if done and column is not None:
                tab.active_filters.setdefault(self.filter_key(grid_ref), {})[column] = {**filter, "column": column}
            actual = self.observed_filters(tab, grid_ref, result) if result and "columns" in result else []
            return {"tab_id": tab.id, "state": "filtered" if done else "filter_unconfirmed",
                    "grid_ref": grid_ref, "current_filter": actual,
                    "rows_visible": len(result.get("rows", [])) if result else None,
                    "empty": result.get("empty") if result else None,
                    **({"empty_confirmed": False} if result and not (result.get("rows") or result.get("empty")) else {})}

    async def open_record(self, tab_id, grid_ref, key):
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            base, before, guard = await self.observed(tab, grid_ref)
            if self.ui.dirty(tab, before):
                return {**before, "state": "unsaved_changes"}
            data = await self.read_ready(tab, base, grid_ref, guard)
            names = {col["name"] for col in data["columns"]}
            if not key.keys() <= names:
                raise OperationError("unknown_grid_key", "Use the grid's technical column names in the business key.")
            known_tabs = {candidate.target_id for candidate, _ in await tab.browser.targets()}
            for _ in range(12):
                target = await self.ui.read(tab, base, "grid_record", ref=grid_ref, key=key, **guard)
                self.ui.require_ready(target)
                if target.get("matches", 0) > 1:
                    raise OperationError("ambiguous_grid_key", "More than one rendered row matches the business key.")
                if target.get("matches") == 1:
                    await tab.click(self.ui.require_point(target, "record link"))
                    return await self.wait_for_record(tab, base, before, known_tabs, key)
                next_data = await self.advance(tab, base, grid_ref, guard, data, 200)
                if next_data is None or next_data["scroll"] == data["scroll"]:
                    break
                data = next_data
            raise OperationError("grid_key_not_found", "The business key did not match the observed rows.",
                                 coverage="rendered_rows")

    async def wait_for_record(self, tab, base, before, known_tabs, key):
        deadline = asyncio.get_running_loop().time() + 8
        last = None
        while asyncio.get_running_loop().time() < deadline:
            inventory = await tab.browser.targets()
            opened = [candidate for candidate, _ in inventory if candidate.target_id not in known_tabs
                      and candidate.opener_id == tab.target_id]
            if len(opened) > 1:
                raise OperationError("record_tab_ambiguous", "Chrome opened several tabs from the selected row.", "unknown")
            if opened:
                candidate = opened[0]
                async with candidate.lock:
                    def loaded(data):
                        screen = data.get("screen_id")
                        return (screen and data["state"] == "ready" and not data["busy"] and
                                (not self.ui.key_fields(data) or self.ui.record_key(data)))

                    remaining = max(0, deadline - asyncio.get_running_loop().time())
                    _, settled = await self.ui.wait(lambda: self.ui.read(candidate, base, "screen_state"),
                                                    loaded, seconds=remaining, phase="record_tab_ready_ms")
                    current = await self.ui.snapshot(candidate, base)
                    if settled or loaded(current):
                        return self.record_result(current, key, self.key_aliases.get(current.get("screen_id")),
                                                  before.get("context"))
                    return {**current, "state": "record_navigation_unconfirmed", "requested_key": key}
            else:
                last, _ = await self.ui.wait(lambda: self.ui.snapshot(tab, base),
                                             lambda data: bool(data.get("record_ref")) or
                                             data.get("screen_id") != before["screen_id"], seconds=0.25)
                if last and last["state"] in ("unsaved_changes", "manual_dialog", "login_required", "unsupported_ui"):
                    return last
                if last and last["state"] == "ready" and not last["busy"] and (
                        last.get("record_ref") != before.get("record_ref")
                        or last.get("screen_id") != before["screen_id"]):
                    return self.record_result(last, key, self.key_aliases.get(last.get("screen_id")), before.get("context"))
            await asyncio.sleep(0.25)
        return {**(last or before), "state": "record_navigation_unconfirmed", "requested_key": key}

    @staticmethod
    def record_result(screen, key, aliases=None, context=None):
        if screen["state"] != "ready":
            return screen
        def normalize(name):
            return name.replace("__", ".").casefold()

        observed = screen.get("record", {})
        aliases = aliases or {}
        checked = set()
        for column, value in key.items():
            name = normalize(aliases.get(column, column))
            matches = [field for field in observed if normalize(field) == name]
            if not matches and column not in aliases and "." not in name:
                matches = [field for field in observed if normalize(field).rsplit(".", 1)[-1] == name]
            if len(matches) != 1 or matches[0] in checked or observed[matches[0]] != value:
                break
            checked.add(matches[0])
        same_context = all(screen.get("context", {}).get(name) == value for name, value in (context or {}).items()
                           if value is not None)
        verified = same_context and bool(checked) and len(checked) == len(key) == len(observed)
        return {**screen, "state": "opened" if verified else "record_context_unverified", "requested_key": key}

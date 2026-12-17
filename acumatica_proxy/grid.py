import asyncio
from contextlib import nullcontext
from time import perf_counter

from acumatica_contract import FILTER_OPERATORS, REFERENCE_DEFAULTS, OperationError, json_bytes
from . import metrics
from .modern import NAVIGATION_SECONDS, compact, field_value, identity
from .sites import screen_id
from .text_input import focus_scope
from .values import equivalent


FILTER_LABELS = {
    "equals": ("Equals", "Is Equal To", "Equal"),
    "not_equals": ("Does Not Equal", "Doesn't Equal", "Not Equal"),
    "contains": ("Contains",),
    "starts_with": ("Starts With",),
    "ends_with": ("Ends With",),
    "greater_than": ("Is Greater Than", "Greater Than"),
    "greater_or_equal": ("Is Greater Than or Equal To", "Greater Than or Equal To", "Greater Than or Equal"),
    "less_than": ("Is Less Than", "Less Than"),
    "less_or_equal": ("Is Less Than or Equal To", "Less Than or Equal To", "Less Than or Equal"),
}
ROW_BYTES = 85000
GRID_READ_SECONDS = 12


def reachable(data):
    """A grid editor accepts input at its rendered point or, when covered by its own wrapper, through its focus."""
    return data.get("edit_point") or bool(data.get("grid_editor_open") and data.get("focused") and data.get("editor_ref"))


def matches_cell(observed, expected, editor):
    if editor == "check-box":
        return observed is expected
    return equivalent(observed, expected, editor)


class Grid:
    def __init__(self, modern, key_aliases=None, filter_labels=None):
        self.ui = modern
        aliases = filter_labels if filter_labels is not None else {}
        if not isinstance(aliases, dict) or not aliases.keys() <= FILTER_LABELS.keys() or not all(
                isinstance(labels, list) and all(isinstance(label, str) and label.strip() and len(label) <= 256
                                                 for label in labels) for labels in aliases.values()):
            raise ValueError("filter_operator_labels must map supported operators to visible captions.")
        self.filter_labels = {name: (*aliases.get(name, ()), *labels) for name, labels in FILTER_LABELS.items()}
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
        guard = self.ui.guard_reference(tab, base, before, ref, for_write=for_write, argument="grid_ref")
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

            async def read(observe_only=False, *, reconcile=False, text_check=None, **options):
                return await self.ui.read(tab, base, "grid_cell", ref=grid_ref, column=column,
                                          observe_only=observe_only, editor_role=editor_role, rowId=row_id,
                                          rowRenderId=render_id, rowRenderedKey=rendered_key,
                                          reconcileRow=reconcile, text_check=text_check, **options,
                                          **row, **guard)

            target = await read(boolean)
            self.ui.require_ready(target, allow_dialog=True)
            if key and target.get("matches") == 0 and target.get("column") and not before.get("grid_editors"):
                target = await self.find_row(tab, base, grid_ref, guard, key, read, initial=target)
            if target.get("matches") != 1 or not target.get("column"):
                raise OperationError("grid_cell_unresolved", "Locate the exact row and column using read_grid or filter_grid.",
                                     coverage=target.get("coverage", "rendered_rows"),
                                     **({"coverage_reason": target["coverage_reason"]} if target.get("coverage_reason") else {}))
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
            # A grid view model identity stays the same while the row is edited; later reads follow it.
            model_row = target.get("row_identity") == "model" and bool(target.get("row_id"))
            if model_row:
                row_id = target["row_id"]
            elif row_index is not None:
                render_id, rendered_key = target.get("row_render_id"), target.get("rendered_key")
                if not render_id:
                    raise OperationError("grid_cell_unresolved", "The row has no verifiable rendered identity.")
            can_reconcile = bool(rendered_key and target.get("unique_rendered_key"))
            previous_row = target.get("row_values") or {}
            if target.get("value") == expected and not target.get("grid_editor_open"):
                return {"tab_id": tab_id, "state": "unchanged", "value": expected,
                        "row_index": target.get("row_index"), "row_id": target.get("row_id")}
            if checkbox and target.get("read_only"):
                raise OperationError("grid_cell_read_only", "This checkbox is read-only.")
            if not checkbox and not reachable(target) and not target.get("cell_point"):
                raise OperationError("grid_cell_unavailable", "Inspect the visible cell and its edit permissions.",
                                     **({"obstruction": target["obstruction"]} if target.get("obstruction") else {}))
            opened_editor = False
            if not checkbox and not reachable(target):
                async with focus_scope(tab, target, read) as target:
                    self.ui.require_ready(target, allow_dialog=True)
                    if target.get("matches") != 1 or target.get("column") != column or not target.get("cell_point"):
                        raise OperationError("grid_cell_unresolved", "The cell changed as the tab came to the front.")
                    await tab.click(target["cell_point"], count=2)
                opened_editor = True
                target, _ = await self.ui.wait(
                    lambda: read(True), lambda data: reachable(data) or data["state"] != "ready", seconds=2)
                self.ui.require_ready(target or before, allow_dialog=True)
            editor = (target or {}).get("editor")
            if not checkbox and (not target or not reachable(target) or editor not in {
                    "text", "number", "textarea", "qp-number-editor", "qp-mask-editor", "qp-datetime-edit",
                    "qp-datetime-edit-utc", "qp-time-span",
                    "qp-drop-down", "qp-selector"} or editor_role and editor in {"qp-drop-down", "qp-selector"}):
                if target and target.get("grid_editor_open"):
                    closed = False
                    if opened_editor and target.get("matches") == 1:
                        # Ctrl+Enter ends the untouched edit. Escape would cancel every uncommitted change of the row.
                        await self.end_grid_edit(tab, lambda: read(True))
                        _, closed = await self.ui.wait(lambda: read(True), lambda data: (
                            data["state"] == "ready" and data.get("matches") == 1
                            and not data.get("grid_editor_open")), seconds=0.45)
                    raise OperationError("unsupported_grid_editor", "The opened editor is outside this input path.",
                                         editor_closed=closed, **self.ui.control_evidence(base, "grid_cell_edit", editor))
                raise OperationError("unsupported_grid_editor", "Inspect the active cell with read_visible in its grid.",
                                     **self.ui.control_evidence(base, "grid_cell_edit", editor))
            await tab.observe_network()
            target = await read(not checkbox)
            self.ui.require_ready(target, allow_dialog=True)
            # Without a model identity, the other cells witness that the editor opened on the same row.
            witness = {} if model_row else {name: value for name, value in previous_row.items() if name != column}
            if (target.get("matches") != 1 or target.get("column") != column or target.get("editor") != editor or
                    (model_row and target.get("row_id") != row_id) or
                    any((target.get("row_values") or {}).get(name) != value for name, value in witness.items())):
                raise OperationError("grid_cell_unresolved", "The row changed before editing. Read it again.")
            if checkbox and target.get("value") == expected:
                return {"tab_id": tab_id, "state": "unchanged", "value": expected,
                        "row_index": target.get("row_index"), "row_id": target.get("row_id")}
            if checkbox and target.get("read_only"):
                raise OperationError("grid_cell_read_only", "This checkbox is read-only.")
            point = target.get("cell_point") if checkbox else reachable(target)
            if not point:
                raise OperationError("grid_cell_unavailable", "The intended cell or editor is no longer available.")

            def committed(item):
                return (item["state"] == "ready" and item.get("matches") == 1 and item.get("column") == column
                        and not (item.get("edit_point") or item.get("grid_editor_open"))
                        and matches_cell(field_value(item), expected, editor))

            prior_value = None
            observed_since = 0

            def observed(item):
                nonlocal prior_value, observed_since
                if item["state"] != "ready" or item.get("errors") != before.get("errors"):
                    return True
                if (item["busy"] or tab.network or item.get("dialog_ref") != before.get("dialog_ref")
                        or item.get("matches") != 1 or item.get("column") != column
                        or item.get("edit_point") or item.get("grid_editor_open")):
                    prior_value = None
                    return False
                if committed(item):
                    return True
                if checkbox or item.get("value") is None:
                    return False
                signature = (item.get("row_id"), field_value(item))
                if signature != prior_value:
                    prior_value, observed_since = signature, perf_counter()
                    return False
                return perf_counter() - observed_since >= 0.18

            dispatched = False
            observation_error = None
            try:
                if checkbox:
                    await tab.click(point)
                    dispatched = True
                elif editor == "qp-drop-down":
                    async def choice(control=None):
                        return await read(True, choice_value=expected, choice_commit=control)

                    # A Modern UI grid ends the edit with its own Ctrl+Enter from the focused editor. A scripted
                    # blur leaves focus outside the grid and the choice uncommitted.
                    selected, _ = await self.ui.choose_option(
                        tab, choice, "grid_option_unresolved", allow_dialog=True, commit=False)
                    expected = selected["shown"]
                    dispatched = True
                    if (await read(True)).get("active_editor"):
                        await self.end_grid_edit(tab, lambda: read(True))
                    else:
                        selected, _ = await self.ui.choose_option(
                            tab, choice, "grid_option_unresolved", allow_dialog=True, commit=True)
                else:
                    async def active_editor(check=None):
                        return await read(True, text_check=check)

                    standard = target.get("standard_grid_editor")
                    multiline = editor == "textarea" and standard
                    # A grid time span commits with the grid's Ctrl+Enter. Its input lies under a wrapper that
                    # opens the selector on click, so a click-based commit cannot reach it.
                    blur = not multiline and (editor in {"textarea", "qp-selector", "qp-datetime-edit",
                                                         "qp-datetime-edit-utc"} or editor == "qp-time-span" and not standard)
                    # A multi-line editor keeps Enter and Ctrl+Enter, and a click elsewhere does not commit it.
                    # Shift+Tab is the grid's own cell navigation: it commits the cell and, unlike Tab in the last
                    # cell, never adds a row.
                    delivered = await self.ui.guarded_text(
                            tab, base, target, expected, active_editor, allow_dialog=True, commit=blur,
                            finish_key=None if blur else "Tab" if multiline else "Enter" if standard else "Tab",
                            modifiers=8 if multiline else 2 if standard else 0, error_code="grid_focus_unconfirmed")
                    dispatched = True
                    if delivered and multiline:
                        await self.end_grid_edit(tab, active_editor)
                    if delivered and blur and standard:
                        active, _ = await self.ui.wait(active_editor, lambda data: (
                            data["state"] != "ready" or not data.get("grid_editor_open") or
                            (not tab.network and not data.get("busy") and
                             matches_cell(data.get("editor_value"), expected, editor))), seconds=1.2)
                        if active and active.get("grid_editor_open") and active.get("point"):
                            async with focus_scope(tab, active, active_editor) as current:
                                self.ui.require_ready(current, allow_dialog=True)
                                if (current.get("matches") == 1 and current.get("column") == column
                                        and current.get("editor_ref") == active.get("editor_ref")
                                        and matches_cell(current.get("editor_value"), expected, editor)):
                                    await tab.click(current["point"])
                                    focused = await active_editor({"editor_ref": current["editor_ref"]})
                                    if (focused.get("focused") and focused.get("matches") == 1 and
                                            matches_cell(focused.get("editor_value"), expected, editor)):
                                        await tab.key("Enter", modifiers=2)
                result, settled = await self.ui.wait(lambda: read(True, reconcile=can_reconcile), observed,
                                                      phase="grid_commit_observation_ms")
            except OperationError as error:
                if error.details["code"] == "grid_focus_unconfirmed":
                    raise
                if error.details["code"] != "grid_option_unresolved":
                    result, settled = None, False
                elif error.details["outcome"] != "unknown":
                    raise
                else:
                    dispatched = True
                    observation_error = error.details["code"]
                    try:
                        result, settled = await self.ui.wait(lambda: read(True, reconcile=can_reconcile), observed,
                                                              seconds=1.2, phase="grid_commit_observation_ms")
                    except OperationError:
                        result, settled = None, False
            output = {"tab_id": tab_id, "state": "grid_edit_unconfirmed", "outcome": "unknown"}
            if observation_error:
                output["observation_error"] = observation_error
            if result and result.get("grid_editor_open"):
                output["editor_left_open"] = True
            exact = (result and result.get("state") == "ready" and result.get("matches") == 1
                     and result.get("column") == column and result.get("dialog_ref") == before.get("dialog_ref"))
            if exact:
                # The row is still resolved: report the observed cell and its current row reference. A rendered
                # row_id carries a value hash and changes with every committed cell; a model row_id does not.
                output["observed_value"] = field_value(result)
                if result.get("grid_editor_open") and matches_cell(result.get("editor_value"), expected, editor):
                    output["edit_state"] = "input_in_editor"
                elif settled and not result.get("grid_editor_open") and not committed(result):
                    output["edit_state"] = ("cell_unchanged" if field_value(result) == previous_row.get(column)
                                            else "different_cell_value")
                output.update({name: result[name] for name in ("row_index", "row_id") if result.get(name) is not None})
            if result and result.get("errors") and result["errors"] != before["errors"]:
                return {"tab_id": tab_id, "state": "validation_failed", "errors": result["errors"],
                        "column": column, **{name: result[name] for name in ("row_index", "row_id") if name in result},
                        **{name: result[name] for name in ("validation_coverage", "validation_truncated") if name in result},
                        **({"editor_left_open": True} if output.get("editor_left_open") else {})}
            updated = exact and settled and committed(result)
            if exact and (updated or dispatched) and not before.get("dialog"):
                if updated or field_value(result) != previous_row.get(column):
                    tab.observed_dirty = before.get("record_ref")
                handle = row_id if model_row else json_bytes(key) if key else rendered_key or row_id
                self.ui.track_edit(tab, before.get("record_ref"), ("cell", identity(grid_ref), handle, column),
                                   {"grid": grid_ref, "key": key or {}, "rendered_key": rendered_key,
                                    "row_id": row_id if model_row else None,
                                    "column": column, "value": expected, "editor": editor, "pending": not updated,
                                    "section_path": result.get("section_path", target.get("section_path", []))})
            if updated:
                changed = {name: {"previous": previous_row.get(name), "value": value}
                           for name, value in (result.get("row_values") or {}).items()
                           if previous_row.get(name) != value}
                return {"tab_id": tab_id, "state": "updated", "record_ref": before.get("record_ref"),
                        "row_index": result.get("row_index"), "row_id": result.get("row_id"),
                        "column": result["column"], "value": result["value"],
                        "changed_cells": changed, **({"path": "fallback"} if editor_role else {})}
            if result and result.get("dialog"):
                output["dialog"] = result["dialog"]
            return output

    async def end_grid_edit(self, tab, observe, attempts=3):
        """Leave grid edit mode with the grid's Ctrl+Enter from a focused single-line editor. Never send Escape:
        the grid answers it by cancelling every uncommitted change of the row."""
        for _ in range(attempts):
            current, _ = await self.ui.wait(observe, lambda data: data["state"] != "ready" or not data.get(
                "active_editor") or data["active_editor"].get("focused"), seconds=1)
            editor = (current or {}).get("active_editor")
            if not current or current["state"] != "ready" or not editor or not editor.get("focused"):
                return
            if editor.get("multiline"):
                # Typing Ctrl+Enter here would add a line break to an untouched cell. Move on to another cell.
                await tab.key("Tab", modifiers=8)
                continue
            await tab.key("Enter", modifiers=2)
            return

    async def read_once(self, tab, base, ref, guard, limit=200, *, columns=None):
        result = await self.ui.read(tab, base, "grid_read", ref=ref, limit=limit, columns=columns, **guard)
        self.ui.require_ready(result, allow_dialog=True)
        if "rows" not in result:
            candidates = result.get("candidates", [])
            raise OperationError("ambiguous_grid" if len(candidates) > 1 else "grid_unavailable",
                                 "Inspect the active section and select the intended grid.", candidates=candidates)
        return result

    async def read_ready(self, tab, base, ref, guard, limit=200, *, columns=None, settle=False):
        selection = {"columns": columns} if columns else {}
        async def sample():
            return await self.read_once(tab, base, ref, guard, limit, **selection)

        def loaded(data):
            return not data["busy"] and not tab.network

        def confirmed(data):
            # Zero rows without the grid's empty marker can be a grid that has not rendered yet.
            return loaded(data) and bool(data["rows"] or data["empty"])

        result = await sample()
        if confirmed(result) and not settle:
            return result
        previous = None
        since = perf_counter()

        def stable(data):
            nonlocal previous, since
            if not confirmed(data):
                previous = None
                return False
            if not settle:
                return True
            signature = (data.get("window_signature", data["rows"]), data["empty"], data.get("page"))
            if signature != previous:
                previous, since = signature, perf_counter()
            return perf_counter() - since >= 0.15

        result, settled = await self.ui.wait(sample, stable, seconds=2, phase="grid_ready_ms")
        if settled:
            return result
        if result and result["rows"]:
            return {**result, "settling": True}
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

    async def press_pager(self, tab, base, ref, guard, operation):
        async def observe():
            return await self.ui.read(tab, base, operation, ref=ref, **guard)

        target = await observe()
        if not target.get("point"):
            return False
        pager = target.get("pager_ref")
        async with focus_scope(tab, target, observe) as current:
            if current.get("foreground") is False or current.get("pager_ref") != pager or not current.get("point"):
                return False
            await tab.click(self.ui.require_point(current, "grid page button", allow_dialog=True))
        return True

    async def advance(self, tab, base, ref, guard, data, limit, *, columns=None):
        scroll = data["scroll"]
        if data["remaining_rendered"] or data.get("settling"):
            return None
        can_scroll = data["virtual"] and scroll and scroll.get("ref") and not scroll["end"]
        pageable = data.get("next_page") is True
        page = pageable and (not can_scroll or scroll["end"])
        if page:
            if not await self.press_pager(tab, base, ref, guard, "grid_next_page"):
                return {"stop_reason": "page_control_unconfirmed"}
        elif can_scroll:
            start = perf_counter()
            try:
                async with asyncio.timeout(0.75):
                    target = await self.ui.read(tab, base, "grid_scroll", ref=ref, scroll_ref=scroll["ref"],
                                                scroll_start=scroll["start"], **guard)
                self.ui.require_ready(target, allow_dialog=True)
            except TimeoutError:
                return {"stop_reason": "scroll_step_timeout"}
            finally:
                metrics.elapsed("grid_scroll_ms", start)
            if not target.get("moved"):
                return {"stop_reason": "scroll_no_progress"}
        else:
            return None

        def marker(item):
            return item.get("window_signature", item["rows"])

        previous = marker(data)
        try:
            async with asyncio.timeout(1.75):
                result, settled = await self.ui.wait(
                    lambda: self.read_once(tab, base, ref, guard, limit, **({"columns": columns} if columns else {})),
                    lambda item: not item["busy"] and not tab.network and marker(item) != previous
                    and bool(item["rows"] or item.get("empty")),
                    seconds=1.6, phase="grid_page_ready_ms" if page else "grid_scroll_ready_ms",
                )
        except TimeoutError:
            return {"stop_reason": "page_observation_timeout" if page else "scroll_observation_timeout"}
        if result and settled:
            return {**result, "advanced_page": page}
        return {"stop_reason": "page_no_progress" if page else "scroll_no_progress"}

    async def find_row(self, tab, base, ref, guard, key, observe, *, initial=None):
        target = initial if initial is not None else await observe()
        self.ui.require_ready(target, allow_dialog=True)
        if target.get("matches"):
            return target
        coverage = "rendered_rows"
        stop = None
        try:
            async with asyncio.timeout(GRID_READ_SECONDS):
                data = await self.read_ready(tab, base, ref, guard)
                names = {column["name"] for column in data["columns"]}
                if not key.keys() <= names:
                    raise OperationError("unknown_grid_key", "Use the grid's technical column names in the business key.")
                target = await observe()
                self.ui.require_ready(target, allow_dialog=True)
                if target.get("matches"):
                    return target
                await tab.observe_network()
                if self.after_start(data):
                    data, reached = await self.first_window(tab, base, ref, guard, data, 200)
                    if not reached:
                        stop = "earlier_rows_unread"
                    else:
                        target = await observe()
                        self.ui.require_ready(target, allow_dialog=True)
                        if target.get("matches"):
                            return target
                for _ in range(12):
                    data = await self.advance(tab, base, ref, guard, data, 200)
                    if data is None:
                        break
                    if step_stop := data.get("stop_reason"):
                        stop = step_stop
                        break
                    if data.get("advanced_page"):
                        coverage = "paged_rows"
                    elif coverage == "rendered_rows":
                        coverage = "virtual_rows"
                    target = await observe()
                    self.ui.require_ready(target, allow_dialog=True)
                    if target.get("matches"):
                        return target
        except TimeoutError:
            raise OperationError("grid_key_not_found", "The search reached its time limit.", coverage=coverage) from None
        return {**target, "coverage": coverage, "coverage_reason": stop or "key_not_observed"}

    @staticmethod
    def after_start(data):
        return (data.get("first_page") is False or (data.get("page") or 0) > 1 or
                data.get("virtual") and (data.get("scroll") or {}).get("start", 0) > 2)

    async def first_window(self, tab, base, ref, guard, data, limit, *, columns=None):
        async def sample():
            return await self.read_once(tab, base, ref, guard, limit, columns=columns)

        if data.get("first_page") is False or (data.get("page") or 0) > 1:
            if not await self.press_pager(tab, base, ref, guard, "grid_first_page"):
                return data, False
            previous = data.get("window_signature", data["rows"])
            found, first = await self.ui.wait(sample, lambda current: (
                "rows" in current and not current["busy"] and not tab.network
                and (current.get("first_page") is True or current.get("page") == 1)
                and (current.get("window_signature", current["rows"]) != previous or current.get("empty"))), seconds=2)
            if not first:
                return found if found and "rows" in found else data, False
            data = found
        if data.get("virtual") and (scroll := data.get("scroll")) and scroll["start"] > 2:
            target = await self.ui.read(tab, base, "grid_scroll", ref=ref, scroll_ref=scroll["ref"],
                                        scroll_start=scroll["start"], to_start=True, **guard)
            if not target.get("moved"):
                return data, False
            found, first = await self.ui.wait(sample, lambda current: (
                "rows" in current and not current["busy"] and not tab.network
                and (current.get("scroll") or {}).get("start") in (0, 1, 2)), seconds=1.6)
            return (found if found and "rows" in found else data), first
        return data, not data.get("paged") or data.get("first_page") is True or data.get("page") == 1

    async def read_grid(self, tab_id, grid_ref, limit, columns=None, details=False, start="current", *,
                        locked=False, settle=False):
        tab = self.ui.tab(tab_id)
        async with nullcontext() if locked else tab.lock:
            base, _, guard = await self.observed(tab, grid_ref, allow_dialog=True)
            deadline = asyncio.get_running_loop().time() + GRID_READ_SECONDS
            data = await self.read_ready(tab, base, grid_ref, guard, limit, columns=columns, settle=settle)
            from_start = None
            if start == "first" and not data.get("settling"):
                await tab.observe_network()
                data, from_start = await self.first_window(tab, base, grid_ref, guard, data, limit, columns=columns)
            known = {column["name"] for column in data["columns"]}
            if columns and not set(columns) <= known:
                raise OperationError("unknown_grid_column", "Use the grid's technical column names.",
                                     candidates=sorted(known)[:40])
            first = data
            rows, summaries, seen, seen_summaries, size = [], [], set(), set(), 0
            physical_pages, repeated_rows = {}, 0
            reason = "grid_settling" if data.get("settling") else "grid_start_unconfirmed" if from_start is False else None
            page_number = 0
            for _ in range(12):
                if (data["columns"] != first["columns"] or data["quick_filter"] != first["quick_filter"]
                        or (first["total"] is not None and data["total"] != first["total"])):
                    reason = "grid_changed"
                    break
                for row in data["rows"]:
                    if row.get("row_kind") == "summary":
                        signature = json_bytes(row["values"])
                        if signature not in seen_summaries and len(summaries) < 6:
                            seen_summaries.add(signature)
                            summaries.append(row)
                        continue
                    index = row["index"]
                    identity = (page_number, index) if index is not None else row.get("row_id")
                    if identity is not None and identity in seen:
                        continue
                    if data.get("paged") and row.get("row_id"):
                        physical = (row["row_id"], row.get("rendered_key"), json_bytes(row["values"]))
                        earlier = physical_pages.setdefault(physical, page_number)
                        if earlier != page_number:
                            repeated_rows += 1
                            continue
                    size += len(json_bytes(row))
                    if size > ROW_BYTES:
                        reason = "response_size_limit"
                        break
                    rows.append(row)
                    seen.add(identity)
                    if len(rows) == limit:
                        break
                if reason or len(rows) == limit:
                    break
                if first["total"] == len(rows) and data.get("next_page") is not True:
                    break
                if data.get("response_limited"):
                    reason = "response_size_limit"
                    break
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    reason = "time_limit"
                    break
                try:
                    async with asyncio.timeout(remaining):
                        next_data = await self.advance(tab, base, grid_ref, guard, data, limit, columns=columns)
                except TimeoutError:
                    reason = "time_limit"
                    break
                except OperationError as error:
                    if error.details["code"] not in {"chrome_timeout", "record_context_changed", "manual_dialog"}:
                        raise
                    reason = "time_limit" if error.details["code"] == "chrome_timeout" else "grid_changed"
                    break
                if next_data is None:
                    break
                if reason := next_data.get("stop_reason"):
                    break
                if next_data.get("advanced_page"):
                    page_number += 1
                data = next_data
            indices = [row["index"] for row in rows]
            contiguous = all(a is not None and b is not None and b == a + 1 for a, b in zip(indices, indices[1:]))
            if not reason and len(rows) == limit and (data is first or contiguous):
                coverage = "requested_range"
            elif page_number and not reason:
                coverage = "paged_rows"
            elif first["paged"] and not first["virtual"] and not first["remaining_rendered"] and reason is None:
                coverage = "page"
            else:
                coverage = "rendered_rows"
            total = first["total"]
            start_index = next((row["index"] for row in first["rows"] if row.get("row_kind") != "summary"), None)
            start_page = first.get("page")
            skipped_start = self.after_start(first)
            at_end_window = not data.get("virtual") or (data.get("scroll") or {}).get("end") is True
            end_evidence = total == len(rows) or (total is None and
                           (data.get("empty") or data.get("next_page") is False and start_page == 1 and at_end_window))
            complete = (not (reason or skipped_start or data.get("remaining_rendered")) and
                        data.get("next_page") is not True and end_evidence)
            if skipped_start:
                coverage = "from_current_position"
                reason = reason or "earlier_rows_unread"
            elif total is not None and len(rows) < total and len(rows) < limit and (not reason or coverage == "page"):
                reason = reason or "partial_grid_coverage"
            if coverage != "requested_range" and reason is None:
                reason = "end_of_grid" if complete else "rendered_range"
            shown = [column for column in first["columns"] if not columns or column["name"] in columns]
            rows = [self.shape_row(row, columns) for row in rows]
            output = {"tab_id": tab.id, "columns": shown if details else [column["name"] for column in shown],
                      "rows": rows, "coverage": coverage, "requested_limit": limit, "total_rows": first["total"],
                      "current_filter": self.observed_filters(tab, grid_ref, first), "coverage_reason": reason,
                      **({"start_page": start_page} if start_page is not None else {}),
                      **({"start_index": start_index} if start_index is not None else {})}
            if summaries:
                output["summary_rows"] = [{**self.shape_row(row, columns), "row_kind": "summary"} for row in summaries]
            if data.get("totals"):
                # Footer totals cover the whole grid, not only the rows read.
                output["totals"] = data["totals"]
            if repeated_rows:
                output["repeated_rows"] = repeated_rows
            if first.get("unconfirmed_empty"):
                output.update(empty_confirmed=False, coverage_reason="not_confirmed_empty",
                              hint="No rows and no empty marker. The grid may not have rendered. Use "
                                   "wait_for(grid_rows) or read again before concluding it is empty.")
            if reason == "grid_settling":
                output["settling"] = True
            more = None
            if complete:
                more = False
            elif (total is not None and len(rows) < total or skipped_start or data.get("next_page") is True
                  or data.get("remaining_rendered")):
                more = True
            output["more_rows"] = None if first.get("unconfirmed_empty") else more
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

    async def section(self, tab_id, snapshot, grid_limit, *, header, settle=False):
        """Read fields and grids owned by the header or by the active screen tab."""
        fields = [field for field in snapshot["fields"] if (field.get("section_owner") is None) == header]
        grids = [grid for grid in snapshot["grids"] if (grid.get("section_owner") is None) == header]
        output = {"fields": self.field_values(fields), "grids": []}
        for grid in grids[:6]:
            reference = {**snapshot["ref"], "name": grid["name"], "view": grid["view"], "container": grid["container"]}
            try:
                data = await self.read_grid(tab_id, {**REFERENCE_DEFAULTS, **reference}, grid_limit, locked=True, settle=settle)
            except OperationError as error:
                output["grids"].append({"name": grid["name"], "state": error.details["code"]})
                continue
            output["grids"].append({"name": grid["name"], "label": grid["label"], **{
                key: data[key] for key in ("columns", "rows", "summary_rows", "repeated_rows", "total_rows", "coverage", "coverage_reason",
                                          "start_page", "start_index",
                                          "empty_confirmed", "settling", "more_rows", "hint") if key in data}})
        return output

    async def read_record(self, tab_id, tabs=(), grid_limit=10):
        """Header values plus the fields and grid rows of the requested screen tabs, in one call."""
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            return await self.read_record_locked(tab_id, tabs, grid_limit)

    async def read_record_locked(self, tab_id, tabs, grid_limit):
        first = await self.ui.inspect_screen(tab_id, locked=True)
        self.ui.require_ready(first)
        if first.get("record_settling"):
            return {"tab_id": tab_id, "state": "record_settling", "screen": compact(first)}
        if not first.get("ref"):
            raise OperationError("screen_unavailable", "Open a screen with fields before reading a record.")
        output = {"tab_id": tab_id, "state": "read", "screen": compact(first),
                  "header": await self.section(tab_id, first, grid_limit, header=True), "tabs": {}}
        tab = self.ui.tab(tab_id)
        if self.ui.recent_action(tab, first):
            output["header"]["settling"] = True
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
                result = await self.section(tab_id, snapshot, grid_limit, header=False, settle=selected["state"] == "selected")
                output["tabs"][name] = result
            except OperationError as error:
                output["tabs"][name] = {"state": error.details["code"]}
        current = await self.ui.inspect_screen(tab_id, {"kind": "tabs", "limit": 1}, locked=True)
        if current.get("ref") != first["ref"]:
            output.update(state="record_context_changed", incomplete=True)
        return output

    async def apply_column_filter(self, tab, base, grid_ref, guard, column, operator, value):
        async def header():
            return await self.ui.read(tab, base, "grid_header", column=column, ref=grid_ref, **guard)

        target = await header()
        if not target.get("trigger"):
            await tab.hover(self.ui.require_point(target, "grid column header", allow_dialog=True))
            target = await header()
        if not target.get("trigger"):
            raise OperationError("filter_control_unavailable", "The column's filter command is unavailable.",
                                 **self.ui.control_evidence(base, "grid_column_filter"))
        filters = {"filterParent": guard.get("expectedGridDialog"), "filterID": target.get("filter_dialog_id"),
                   "filterDialog": None, "token": FILTER_OPERATORS[operator], "labels": self.filter_labels[operator],
                   "filterValue": value}

        async def in_popup(want, text_check=None, choice_commit=None):
            return await self.ui.read(tab, base, want, text_check=text_check, choice_commit=choice_commit, **filters, **guard)

        async def condition(commit=None):
            return await in_popup("filter_condition", choice_commit=commit)

        await tab.click(self.ui.require_point(target, "column filter command", allow_dialog=True))
        popup, opened = await self.ui.wait(lambda: in_popup("filter_condition"), lambda data: data.get("filter_scope"),
                                           seconds=2.5)
        if not opened:
            raise OperationError("filter_control_unavailable", "The grid's filter popup could not be verified.", "unknown",
                                 **self.ui.control_evidence(base, "grid_column_filter"))
        filters["filterDialog"] = popup["filter_scope"]
        try:
            observed = await condition()
            if not observed.get("selected"):
                await self.ui.choose_option(tab, condition, "filter_operator_unavailable", allow_dialog=True, commit=True)

            async def editor(check=None):
                return await in_popup("filter_value", check)

            field = await editor()
            if not (field.get("point") or field.get("reveal") or field.get("choice")):
                field, _ = await self.ui.wait(
                    editor, lambda data: data.get("point") or data.get("reveal") or data.get("choice"), seconds=0.8)
            if field and field.get("reveal"):
                await tab.click(field["reveal"])
                field, _ = await self.ui.wait(editor, lambda data: data.get("point") or data.get("choice"), seconds=1)
            if field and field.get("choice"):
                async def value_choice(commit=None):
                    return await in_popup("filter_value", choice_commit=commit)

                await self.ui.choose_option(tab, value_choice, "filter_value_unavailable", allow_dialog=True, commit=True)
            else:
                self.ui.require_point(field or popup, "filter value", allow_dialog=True)
                if field.get("value") != value and not await self.ui.guarded_text(
                        tab, base, field, value, editor, allow_dialog=True, commit=True):
                    raise OperationError("filter_input_unconfirmed", "Verify the value in the filter popup.", "unknown")
            apply = await in_popup("filter_apply")
            self.ui.require_point(apply, "apply filter", allow_dialog=True)
        except OperationError as error:
            closed = False
            try:
                cancel, ready = await self.ui.wait(
                    lambda: in_popup("filter_cancel"), lambda data: (
                        data.get("filter_scope") == filters["filterDialog"] and data.get("point")) or
                    (data["state"] == "ready" and data.get("dialog_ref") == filters["filterParent"]), seconds=0.65)
                if ready and cancel.get("filter_scope") == filters["filterDialog"]:
                    await tab.click(cancel["point"])
                    _, closed = await self.ui.wait(lambda: in_popup("filter_cancel"), lambda data: (
                        data["state"] == "ready" and data.get("dialog_ref") == filters["filterParent"]), seconds=2)
                else:
                    closed = ready
            except OperationError:
                pass
            raise OperationError.from_details({**error.details, "popup_closed": closed}) from error
        async def apply_control():
            return await in_popup("filter_apply")

        async with focus_scope(tab, apply, apply_control) as apply:
            if apply.get("filter_scope") != filters["filterDialog"] or apply.get("foreground") is False:
                raise OperationError("filter_input_unconfirmed", "Verify the current filter and its Apply button.")
            await tab.click(self.ui.require_point(apply, "apply filter", allow_dialog=True))
        return target["column_name"], filters["filterDialog"]

    async def filter_grid(self, tab_id, grid_ref, filter):
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            column = filter.get("column")
            base, _, guard = await self.observed(tab, grid_ref, allow_dialog=True)
            await tab.observe_network()
            operator, value = filter["operator"], filter["value"]
            value = "" if value is None else str(value)
            before_rows = None
            previous_column = None
            filter_dialog = None
            epoch = getattr(tab, "network_epoch", None)

            def rows_signature(data):
                return data.get("window_signature", data["rows"]), data["empty"], data["total"]

            if column is None:
                if operator != "contains":
                    raise OperationError("filter_column_required", "Use a column for conditions other than quick search.")
                async def quick(check=None):
                    return await self.ui.read(tab, base, "grid_quick", ref=grid_ref, text_check=check, **guard)

                target = await quick()
                self.ui.require_point(target, "grid quick search", allow_dialog=True)
                if target.get("quick_filter") != value:
                    prior = await self.read_once(tab, base, grid_ref, guard, 15)
                    before_rows = rows_signature(prior)
                    if not await self.ui.guarded_text(tab, base, target, value, quick, allow_dialog=True,
                                                      finish_key="Enter", error_code="grid_focus_unconfirmed"):
                        raise OperationError("filter_input_unconfirmed", "Verify the current grid search text.", "unknown")
            else:
                prior = await self.read_once(tab, base, grid_ref, guard, 15)
                column, filter_dialog = await self.apply_column_filter(tab, base, grid_ref, guard, column, operator, value)
                previous_column = next((item for item in prior["columns"] if item["name"] == column), None)
                before_rows = rows_signature(prior)
            stable = None

            def applied(data):
                nonlocal stable
                if data["state"] != "ready" or data.get("busy") or tab.network or "rows" not in data:
                    return False
                signature = rows_signature(data)
                if column is None:
                    observed = data["quick_filter"] == value
                    unchanged = before_rows == signature
                else:
                    current = next((item for item in data["columns"] if item["name"] == column), None)
                    observed = bool(current and current["filtered"] and current["filter_value"] in (None, value))
                    unchanged = current == previous_column and before_rows == signature
                if unchanged and getattr(tab, "network_epoch", None) == epoch:
                    return False
                done = observed and signature == stable
                stable = signature if observed else None
                return done

            async def read_after_dispatch():
                data = await self.ui.read(tab, base, "grid_read", ref=grid_ref, limit=15, **guard)
                if filter_dialog and data.get("dialog_ref") == filter_dialog and data["state"] == "manual_dialog":
                    return {**data, "state": "filter_closing"}
                return data

            result, done = await self.ui.wait(read_after_dispatch, applied, seconds=3)
            if result and result["state"] in ("login_required", "unsaved_changes", "manual_dialog"):
                return result
            if done and column is not None:
                tab.active_filters.setdefault(self.filter_key(grid_ref), {})[column] = {**filter, "column": column}
            actual = self.observed_filters(tab, grid_ref, result) if result and "columns" in result else []
            return {"tab_id": tab.id, "state": "filtered" if done else "filter_unconfirmed",
                    "grid_ref": grid_ref, "current_filter": actual,
                    "rows_visible": result.get("rendered_count", len(result["rows"])) if done else None,
                    **({"rows_coverage": "rendered_rows"} if done else {}),
                    **({"settling": True} if not done else {}),
                    "empty": result.get("empty") if result else None,
                    **({"empty_confirmed": False} if result and not (result.get("rows") or result.get("empty")) else {})}

    async def open_record(self, tab_id, grid_ref, key):
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            base, before, guard = await self.observed(tab, grid_ref)
            if self.ui.dirty(tab, before):
                return {**before, "state": "unsaved_changes"}
            async def row():
                return await self.ui.read(tab, base, "grid_record", ref=grid_ref, key=key, **guard)

            target = await self.find_row(tab, base, grid_ref, guard, key, row)
            self.ui.require_ready(target)
            if target.get("matches", 0) > 1:
                raise OperationError("ambiguous_grid_key", "More than one rendered row matches the business key.")
            if target.get("matches") == 1:
                known_tabs = {candidate.target_id for candidate, _ in await tab.browser.targets()}
                async with focus_scope(tab, target, row) as current:
                    if (current.get("foreground") is False or current.get("matches") != 1 or
                            any(current.get(name) != target.get(name) for name in ("link_ref", "link_key", "destination"))):
                        raise OperationError("record_link_changed", "Inspect the intended row and its current link.")
                    await tab.click(self.ui.require_point(current, "record link"))
                return await self.wait_for_record(tab, base, before, known_tabs, key,
                                                  current.get("destination"), current.get("link_key"))
            raise OperationError("grid_key_not_found", "The business key did not match the observed rows.",
                                 coverage=target.get("coverage", "rendered_rows"),
                                 **({"coverage_reason": target["coverage_reason"]} if target.get("coverage_reason") else {}))

    async def wait_for_record(self, tab, base, before, known_tabs, key, destination=None, link_key=None):
        loop = asyncio.get_running_loop()
        started = loop.time()
        deadline = started + 8
        last = None
        bound_scope = None
        attempted_scope = None
        previous_ready = None

        def verify(current):
            aliases = {**current.get("record_link_mapping", {}), **self.key_aliases.get(current.get("screen_id"), {})}
            route_keys = ()
            if destination:
                if destination.get("screen_id") != current.get("screen_id"):
                    return {**current, "state": "record_context_unverified", "requested_key": key,
                            "key_verification": "destination_screen_changed"}
                aliases = {**destination["mapping"], **aliases}
                route_keys = destination.get("route_keys", ())
            return self.record_result(current, key, aliases, before.get("context"), route_keys=route_keys)

        def mode(candidate):
            return ("read_only" if self.ui.profile == "read_only" or candidate.target_id in
                    getattr(candidate.browser, "read_only_targets", ()) else "write_enabled")

        def transitioned(data):
            return (data.get("screen_id") != before.get("screen_id") or
                    bool(data.get("screen_view_ref") and data["screen_view_ref"] != before.get("screen_view_ref")))

        async def sample(candidate, *, child=False):
            nonlocal bound_scope, attempted_scope, deadline
            data = await self.ui.snapshot(candidate, base)
            screen, view = data.get("screen_id"), data.get("screen_view_ref")
            context = before.get("context") or {}
            progress = child or (screen and screen != before.get("screen_id")) or (
                transitioned(data) and data.get("key_fields") and data["state"] == "ready")
            if progress and data["state"] in {"ready", "screen_loading"}:
                deadline = started + NAVIGATION_SECONDS
            scope = (candidate.target_id, candidate.navigation_epoch, screen, view)
            attempt = scope, getattr(candidate, "network_epoch", None)
            if (attempted_scope != attempt and bound_scope in (None, scope)
                    and screen and view and not data.get("new_record")
                    and data["state"] == "ready" and data.get("key_fields") and not data.get("busy")
                    and not data.get("dialog") and not candidate.network and progress and mode(candidate) == "read_only"
                    and data.get("context") == context and (not destination or destination["screen_id"] == screen)
                    and (link_key or (destination and destination.get("route_keys")))):
                # The clicked link can corroborate a masked key in this newly observed read-only view.
                await candidate.observe_network()
                candidate.record_link = {"base": base, "epoch": candidate.navigation_epoch,
                                         "network_epoch": candidate.network_epoch,
                                         "proof": {"screen": screen, "view": view, "context": context,
                                                   "route_keys": (destination or {}).get("route_keys", []),
                                                   **(link_key or {})}}
                attempted_scope = attempt
                data = await self.ui.snapshot(candidate, base)
                if data.get("record_ref"):
                    bound_scope = scope
            return {**data, "tab_mode": mode(candidate)}

        def loaded(data):
            return (data.get("screen_id") and data["state"] == "ready" and not data.get("busy")
                    and not data.get("record_settling") and bool(data.get("record_ref")))

        def stable(data):
            nonlocal previous_ready
            signature = (data.get("screen_view_ref"), data["record_ref"]) if loaded(data) else None
            verified = signature is not None and signature == previous_ready
            previous_ready = signature
            return verified

        def pending(data):
            return {**{name: value for name, value in data.items() if name not in {"ref", "record_ref"}},
                    "state": "record_navigation_unconfirmed", "requested_key": key,
                    "reason": "record_identity_pending" if data.get("screen_id") else "destination_loading"}

        while asyncio.get_running_loop().time() < deadline:
            inventory = await tab.browser.targets()
            opened = [candidate for candidate, _ in inventory if candidate.target_id not in known_tabs
                      and candidate.opener_id == tab.target_id]
            if len(opened) > 1:
                raise OperationError("record_tab_ambiguous", "Chrome opened several tabs from the selected row.", "unknown")
            if opened:
                candidate = opened[0]
                candidate.related_base = base
                async with candidate.lock:
                    remaining = max(0, started + NAVIGATION_SECONDS - loop.time())
                    current, settled = await self.ui.wait(lambda: sample(candidate, child=True), stable,
                                                           seconds=remaining, phase="record_tab_ready_ms")
                    current = current or {"tab_id": candidate.id, "tab_mode": mode(candidate)}
                    if current.get("state") == "tab_site_changed":
                        return {"tab_id": tab.id, "state": "record_context_unverified", "requested_key": key,
                                "key_verification": "destination_site_changed"}
                    return verify(current) if settled and loaded(current) else pending(current)
            else:
                last, settled = await self.ui.wait(lambda: sample(tab), lambda data: stable(data) and (
                    transitioned(data) or data.get("record_ref") != before.get("record_ref")), seconds=0.25)
                if last and last["state"] in ("unsaved_changes", "manual_dialog", "login_required", "unsupported_ui"):
                    return last
                if last and settled:
                    return verify(last)
            await asyncio.sleep(0.25)
        return pending(last or before)

    @staticmethod
    def record_result(screen, key, aliases=None, context=None, *, route_keys=()):
        if screen["state"] != "ready":
            return screen
        def normalize(name):
            return name.replace("__", ".").casefold()

        observed = screen.get("record", {})
        aliases = aliases or {}
        route_keys = tuple((name, value) for name, value in route_keys)

        def find_fields(name, *, allow_suffix):
            exact = [field for field in observed if normalize(field) == name]
            if exact or not allow_suffix or "." in name:
                return exact
            return [field for field in observed if normalize(field).rsplit(".", 1)[-1] == name]

        checked = set()
        for column, value in key.items():
            alias = aliases.get(column, column)
            matches = find_fields(normalize(alias), allow_suffix=column not in aliases or (alias, value) in route_keys)
            if len(matches) != 1 or matches[0] in checked or observed[matches[0]] != value:
                break
            checked.add(matches[0])
        matched_request = bool(checked) and len(checked) == len(key)
        if matched_request:
            # Route parameters may prove additional discriminators on a composite destination key.
            route_proof = {}
            for name, value in route_keys:
                matches = find_fields(normalize(name), allow_suffix=True)
                if len(matches) == 1:
                    route_proof.setdefault(matches[0], []).append(value)
            matched_request = all(route_proof.get(field, [observed[field]]) == [observed[field]] for field in checked)
            checked.update(field for field in observed if route_proof.get(field) == [observed[field]])
        same_context = all(screen.get("context", {}).get(name) == value for name, value in (context or {}).items()
                           if value is not None)
        verified = same_context and matched_request and len(checked) == len(observed)
        return {**screen, "state": "opened" if verified else "record_context_unverified", "requested_key": key,
                "key_verification": "matched" if verified else "context_changed" if not same_context
                else "field_mapping_or_value_unconfirmed"}

import asyncio
from decimal import Decimal, InvalidOperation
import re

from acumatica_contract import FILTER_OPERATORS, OperationError, json_bytes

from .modern import identity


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
    def __init__(self, modern):
        self.ui = modern

    async def observed(self, tab, ref):
        base = await self.ui.current_base(tab)
        before = await self.ui.snapshot(tab, base)
        self.ui.require_ready(before)
        return base, before, self.ui.guard_reference(tab, base, before, ref)

    async def set_grid_cell(self, tab_id, grid_ref, key, column, value):
        if type(value) is bool:
            raise OperationError("unsupported_grid_editor", "Use a text, date, or numeric grid cell.")
        expected = "" if value is None else str(value).strip()
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            base, before, guard = await self.observed(tab, grid_ref)

            async def read(observe_only=False):
                return await self.ui.read(tab, base, "grid_cell", ref=grid_ref, key=key, column=column,
                                          observe_only=observe_only, **guard)

            target = await read()
            self.ui.require_ready(target)
            if target.get("matches") != 1 or not target.get("column"):
                raise OperationError("grid_cell_unresolved", "Locate the exact key and column using read_grid or filter_grid.",
                                     coverage="rendered_rows")
            if target["column"] in key:
                raise OperationError("grid_key_edit_unsupported", "Use a field outside the row key for this grid edit.")
            if target.get("value") == expected:
                return {"tab_id": tab_id, "state": "unchanged", "value": expected}
            if not target.get("edit_point") and not target.get("cell_point"):
                raise OperationError("grid_cell_unavailable", "Inspect the visible cell and its edit permissions.")
            if not target.get("edit_point"):
                await tab.click(target["cell_point"], count=2)
                target, _ = await self.ui.wait(lambda: read(True), lambda data: data.get("edit_point") or data.get("dialog"),
                                               seconds=2)
                self.ui.require_ready(target or before)
            editor = (target or {}).get("editor")
            if not target or not target.get("edit_point") or editor not in {
                    "text", "number", "textarea", "qp-number-editor", "qp-mask-editor", "qp-datetime-edit"}:
                raise OperationError("unsupported_grid_editor", "Inspect this cell's active editor in Chrome.")
            await tab.observe_network()
            try:
                await tab.enter_text(target["edit_point"], expected)
                await tab.key("Tab")
                result, settled = await self.ui.wait(
                    lambda: read(True),
                    lambda item: (not item.get("edit_point") and not item["busy"] and not tab.network
                                  and matches_cell(item.get("value"), expected, editor))
                    or item.get("dialog") or item.get("errors") != before.get("errors"))
            except OperationError:
                result, settled = None, False
            output = {"tab_id": tab_id, "state": "grid_edit_unconfirmed", "outcome": "unknown"}
            if result and result.get("errors") and result["errors"] != before["errors"]:
                return {"tab_id": tab_id, "state": "validation_failed", "errors": result["errors"]}
            if settled and result and result.get("state") == "ready" and not result.get("dialog") and matches_cell(
                    result.get("value"), expected, editor):
                tab.observed_dirty = before.get("record_ref")
                return {"tab_id": tab_id, "state": "updated", "record_ref": before.get("record_ref"),
                        "column": result["column"], "value": result["value"]}
            if result and result.get("dialog"):
                output["dialog"] = result["dialog"]
            return output

    async def read_once(self, tab, base, ref, guard, limit=200):
        result = await self.ui.read(tab, base, "grid_read", ref=ref, limit=limit, **guard)
        self.ui.require_ready(result)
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

        result = await sample()
        if loaded(result):
            return result
        result, settled = await self.ui.wait(sample, loaded, seconds=2, phase="grid_ready_ms")
        if not settled:
            raise OperationError("grid_loading", "The grid is still loading. Check the same grid again.")
        return result

    @staticmethod
    def filter_key(ref):
        return ref["screen_id"], identity(ref), tuple(sorted(ref.get("record_key", {}).items()))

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

    async def read_grid(self, tab_id, grid_ref, limit):
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            base, _, guard = await self.observed(tab, grid_ref)
            data = await self.read_ready(tab, base, grid_ref, guard, limit)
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
            return {"tab_id": tab.id, "grid_ref": grid_ref, "columns": first["columns"], "rows": rows,
                    "coverage": coverage, "requested_limit": limit, "total_rows": first["total"],
                    "current_filter": self.observed_filters(tab, grid_ref, first), "coverage_reason": reason}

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
            base, _, guard = await self.observed(tab, grid_ref)
            await tab.observe_network()
            operator, value = filter["operator"], filter["value"]
            column = filter.get("column")
            value = "" if value is None else str(value)
            if column is None:
                if operator != "contains":
                    raise OperationError("filter_column_required", "Use a column for conditions other than quick search.")
                target = await self.ui.read(tab, base, "grid_quick", ref=grid_ref, **guard)
                await tab.enter_text(self.ui.require_point(target, "grid quick search"), value)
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
                if data.get("dialog") or data.get("busy") or tab.network or "rows" not in data:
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
            if done and result["state"] in ("login_required", "unsaved_changes", "manual_dialog"):
                return result
            if done and column is not None:
                tab.active_filters.setdefault(self.filter_key(grid_ref), {})[column] = {**filter, "column": column}
            actual = self.observed_filters(tab, grid_ref, result) if result and "columns" in result else []
            return {"tab_id": tab.id, "state": "filtered" if done else "filter_unconfirmed",
                    "grid_ref": grid_ref, "current_filter": actual,
                    "rows_visible": len(result.get("rows", [])) if result else None,
                    "empty": result.get("empty") if result else None}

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
                                (screen not in self.ui.keys or self.ui.record_key(data)))

                    remaining = max(0, deadline - asyncio.get_running_loop().time())
                    _, settled = await self.ui.wait(lambda: self.ui.read(candidate, base, "screen_state"),
                                                    loaded, seconds=remaining, phase="record_tab_ready_ms")
                    current = await self.ui.snapshot(candidate, base)
                    if settled or loaded(current):
                        return self.record_result(current, key)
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
                    return self.record_result(last, key)
            await asyncio.sleep(0.25)
        return {**(last or before), "state": "record_navigation_unconfirmed", "requested_key": key}

    @staticmethod
    def record_result(screen, key):
        if screen["state"] != "ready":
            return screen
        aliases = {"arrefnbr": "refnbr", "ardoctype": "doctype"} if screen.get("screen_id") == "AR301000" else {}

        def normalize(name):
            normalized = re.split(r"__|\.", name)[-1].casefold()
            return aliases.get(normalized, normalized)
        observed = {normalize(name): value for name, value in screen.get("record", {}).items()}
        requested = {normalize(name): value for name, value in key.items()}
        verified = bool(set(requested) & set(observed)) and all(
            requested[name] == observed[name] for name in requested.keys() & observed.keys()
        )
        return {**screen, "state": "opened" if verified else "record_context_unverified", "requested_key": key}

import asyncio
from types import SimpleNamespace
import unittest

from acumatica_contract import CATALOG, OperationError, validate_arguments
from acumatica_mcp.backend import BackendClient
from acumatica_proxy.browser import Browser
from acumatica_proxy.response_size import fit
from acumatica_proxy.evidence import Evidence
from acumatica_proxy.grid import Grid
from acumatica_proxy.modern import Modern, changed_fields, grid_changes


def make_modern(**settings):
    return Modern(SimpleNamespace(), SimpleNamespace(data=settings))


FIELD = {"name": "Status", "view": "Doc", "container": "form", "label": "Status", "role": "text"}


class FieldIdentityTests(unittest.TestCase):
    def test_field_that_becomes_read_only_is_still_reported(self):
        before = {"fields": [{**FIELD, "value": "A"}]}
        after = {"fields": [{**FIELD, "role": "field", "label": "Status (locked)", "value": "B"}]}
        self.assertEqual([item["value"] for item in changed_fields(before, after)], ["B"])


class GridChangeTests(unittest.TestCase):
    def state(self, rows, indexes, sig):
        return {"grid_state": [{"name": "G", "id": "g1", "container": "c", "rows": rows, "indexes": indexes, "sig": sig}]}

    def test_added_row_is_reported_with_its_index(self):
        changes = grid_changes(self.state(1, [0], 5), self.state(2, [0, 1], 9))
        self.assertEqual(changes, [{"grid": "G", "container": "c", "rows": 2, "previous_rows": 1,
                                    "added_indexes": [1]}])

    def test_unchanged_grid_reports_nothing(self):
        self.assertEqual(grid_changes(self.state(1, [0], 5), self.state(1, [0], 5)), [])

    def test_same_size_window_reports_content_change(self):
        changes = grid_changes(self.state(1, [0], 5), self.state(1, [0], 9))
        self.assertEqual(changes, [{"grid": "G", "container": "c", "rows": 1, "previous_rows": 1,
                                    "rendered_content_changed": True}])


class BudgetTests(unittest.TestCase):
    def test_lists_are_cut_and_the_result_is_marked(self):
        result = {"state": "x", "coverage": "requested_range", "rows": [{"v": "x" * 100}] * 50}
        fitted, cut = fit(result, 1500)
        self.assertTrue(cut)
        self.assertTrue(fitted["truncated"])
        self.assertLess(len(fitted["rows"]), 50)
        self.assertEqual(fitted["coverage"], "rendered_rows")
        self.assertEqual(fitted["coverage_reason"], "response_budget")

    def test_long_text_is_shortened_when_no_list_is_left(self):
        fitted, cut = fit({"text": "x" * 5000, "controls": [1]}, 1500)
        self.assertTrue(cut)
        self.assertLess(len(fitted["text"]), 2000)

    def test_small_result_is_returned_unchanged(self):
        result = {"rows": [1]}
        self.assertEqual(fit(result, 1500), (result, False))


class ReadOnlyTests(unittest.TestCase):
    def test_tab_mode_blocks_edits_but_allows_navigation(self):
        ui = make_modern()
        browser = Browser(None, True)
        ui.tab = browser.tab
        asyncio.run(ui.set_tab_mode("t1", "read_only"))
        with self.assertRaises(OperationError) as error:
            asyncio.run(ui.set_field("t1", {}, "x"))
        self.assertEqual(error.exception.details["code"], "read_only_tab")
        with self.assertRaises(OperationError):
            ui.check_command("t1", "Recalculate", tab=ui.tab("t1"))
        ui.check_command("t1", "Next", tab=ui.tab("t1"))
        ui.check_command("t1", "Cancel", "dialog", tab=ui.tab("t1"))
        ui.check_command("t2", "Recalculate", tab=ui.tab("t2"))

    def test_read_only_profile_covers_every_tab(self):
        ui = make_modern(action_policy={"profile": "read_only"})
        tab = Browser(None, True).tab("any")
        for call in (lambda: ui.require_write("any"), lambda: ui.check_command("any", "Save", tab=tab)):
            with self.assertRaises(OperationError):
                call()

    def test_process_profile_unlocks_release_but_not_delete(self):
        ui = make_modern(action_policy={"profile": "edit_and_process"})
        ui.check_command("t", "Release")
        with self.assertRaises(OperationError):
            ui.check_command("t", "Delete")

    def test_unknown_profile_is_rejected(self):
        with self.assertRaises(ValueError):
            make_modern(action_policy={"profile": "root"})


class EvidenceTests(unittest.TestCase):
    def test_log_keeps_targets_but_not_entered_values(self):
        log = Evidence(limit=3)
        for index in range(4):
            log.record("set_field", {"tab_id": "t", "field_ref": {"name": "Qty"}, "value": "secret-value"},
                       {"state": "updated", "changed_fields": [{"name": "Qty", "label": "Qty"}],
                        "validation": [{"field": "Qty", "message": "Rejected value secret-value"}]})
        log.record("open_screen", {"tab_id": "u", "screen_id": "AB123456"}, {"state": "ready", "screen_id": "AB123456"})
        read = log.read("t")
        self.assertEqual(len(read["entries"]), 2)
        self.assertNotIn("secret-value", str(log.read()))
        self.assertEqual(read["entries"][0]["target"]["error_count"], 1)
        self.assertEqual(log.read("u")["entries"][0]["target"], {"screen_id": "AB123456"})


class ContractTests(unittest.TestCase):
    def test_grid_cell_needs_exactly_one_row_address(self):
        base = {"tab_id": "t", "column": "Amount", "value": "1",
                "grid_ref": {"tab_id": "t", "screen_id": "AB123456", "name": "G"}}
        validate_arguments("set_grid_cell", {**base, "row_index": 2, "row_id": "observed"})
        validate_arguments("set_grid_cell", {**base, "key": {"Task": "A"}})
        for extra in ({}, {"row_index": 1}, {"row_index": 1, "row_id": "observed", "key": {"Task": "A"}}):
            with self.assertRaises(OperationError):
                validate_arguments("set_grid_cell", {**base, **extra})

    def test_array_arguments_are_validated(self):
        validate_arguments("read_record", {"tab_id": "t", "tabs": ["A", "B"]})
        with self.assertRaises(OperationError):
            validate_arguments("read_record", {"tab_id": "t", "tabs": [1]})

    def test_find_screen_takes_a_screen_id_or_a_caption(self):
        validate_arguments("find_screen", {"tab_id": "t", "screen_id": "AB123456"})
        args = validate_arguments("find_screen", {"tab_id": "t", "query": "Some Caption", "open": True})
        self.assertTrue(args["open"])
        for extra in ({}, {"screen_id": "AB123456", "query": "x"}):
            with self.assertRaises(OperationError):
                validate_arguments("find_screen", {"tab_id": "t", **extra})

    def test_open_screen_defaults_to_a_summary(self):
        args = validate_arguments("open_screen", {"tab_id": "t", "screen_id": "AB123456"})
        self.assertEqual(args["detail"], "summary")


class CatalogMismatchTests(unittest.TestCase):
    def test_outdated_facade_is_told_to_reconnect(self):
        client = BackendClient("unused")
        client.request = lambda config, method, path, *a, **k: {"backend_version": "9.9.9", "catalog": "other"}
        with self.assertRaises(OperationError) as error:
            client._invoke(SimpleNamespace(timeout=5), "r" * 32, "list_sites", {}, SimpleNamespace(is_set=lambda: False))
        self.assertEqual(error.exception.details["code"], "contract_mismatch")
        self.assertIn("Reconnect", error.exception.details["message"])

    def test_matching_catalog_proceeds(self):
        client = BackendClient("unused")
        calls = []

        def request(config, method, path, *a, **k):
            calls.append(path)
            return {"catalog": CATALOG} if path == "/health" else {"request_id": "r" * 32, "result": {"ok": 1}}

        client.request = request
        result = client._invoke(SimpleNamespace(timeout=5), "r" * 32, "list_sites", {}, SimpleNamespace(is_set=lambda: False))
        self.assertEqual(result, {"ok": 1})


class SummaryTests(unittest.TestCase):
    def test_summary_carries_the_shared_reference_and_counts(self):
        ui = make_modern()
        snapshot = {"tab_id": "t", "state": "ready", "screen_id": "AB123456", "ref": {"tab_id": "t", "screen_id": "AB123456"},
                    "fields": [FIELD] * 3, "actions": [1, 2], "grids": [{"name": "G", "label": "Lines"}],
                    "grid_state": [{"name": "G", "rows": 4}], "key_fields": ["Doc.Ref"]}
        summary = ui.present(snapshot)
        self.assertEqual(summary["counts"], {"fields": 3, "actions": 2, "grids": [{"name": "G", "label": "Lines", "rows": 4}]})
        self.assertEqual(summary["ref"], snapshot["ref"])
        self.assertNotIn("fields", summary)
        self.assertIn("fields", ui.present(snapshot, "full"))


class RowShapeTests(unittest.TestCase):
    def test_rows_keep_selected_columns_and_drop_an_empty_key(self):
        row = {"index": 3, "values": {"A": "1", "B": "2"}, "rendered_key": None}
        self.assertEqual(Grid.shape_row(row, ["B"]), {"index": 3, "values": {"B": "2"}})
        self.assertEqual(Grid.shape_row({**row, "rendered_key": "k"}, None)["rendered_key"], "k")


class WaitForTests(unittest.TestCase):
    def test_field_value_condition_is_met_after_a_rerender(self):
        class Stub(Modern):
            def __init__(self):
                super().__init__(SimpleNamespace(), SimpleNamespace(data={}))
                self.reads = 0

            async def current_base(self, tab):
                return "http://x/"

            async def snapshot(self, tab, base, target=None):
                self.reads += 1
                return {"state": "ready", "busy": False, "dialog": None, "errors": [], "tab_id": "t",
                        "screen_id": "AB123456", "grid_state": [{"name": "G", "id": "", "container": "", "rows": 2}],
                        "fields": [{**FIELD, "value": "Open" if self.reads > 2 else "Hold"}]}

        class Lock:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        async def observe_network():
            return None

        ui = Stub()
        ui.tab = lambda tab_id: SimpleNamespace(lock=Lock(), network=False, observe_network=observe_network, id="t")
        result = asyncio.run(ui.wait_for("t", {"kind": "field_value", "field": "Status", "value": "Open"}, 3000))
        self.assertEqual(result["state"], "met")
        self.assertEqual(result["observed_value"], "Open")
        rows = asyncio.run(ui.wait_for("t", {"kind": "grid_rows", "name": "G", "at_least": 2}, 1000))
        self.assertEqual((rows["state"], rows["rows"]), ("met", 2))
        late = asyncio.run(ui.wait_for("t", {"kind": "grid_rows", "name": "G", "equals": 9}, 300))
        self.assertEqual(late["state"], "not_met")



class ApplicationTests(unittest.TestCase):
    def test_budget_and_evidence_wrap_every_call(self):
        from acumatica_proxy.server import Application

        async def read_grid(tab_id, limit):
            return {"state": "ok", "rows": [{"v": "x" * 80}] * limit}

        evidence = Evidence()
        app = Application({"read_grid": read_grid, "get_evidence": lambda **a: None}, lambda: {}, evidence=evidence)
        reply = asyncio.run(app.invoke("a" * 32, "read_grid", {"tab_id": "t", "limit": 100, "max_bytes": 2000}, 5))
        self.assertTrue(reply["result"]["truncated"])
        self.assertLess(len(reply["result"]["rows"]), 100)
        self.assertEqual(evidence.read("t")["entries"][0]["tool"], "read_grid")


class SettledReadTests(unittest.TestCase):
    def test_grid_without_rows_or_empty_marker_is_reported_as_loading(self):
        ui = make_modern()
        snapshot = {"tab_id": "t", "state": "ready", "screen_id": "AB123456", "ref": {}, "fields": [], "actions": [],
                    "grids": [{"name": "G", "label": ""}, {"name": "H", "label": ""}],
                    "grid_state": [{"name": "G", "rows": 0, "loaded": False}, {"name": "H", "rows": 0, "loaded": True}]}
        summary = ui.present(snapshot)
        self.assertEqual([grid["rows"] for grid in summary["counts"]["grids"]], [None, 0])
        self.assertEqual(summary["settling"]["grids"], ["G"])

    def test_row_count_condition_is_not_met_by_an_unsettled_grid(self):
        data = {"grid_state": [{"name": "G", "id": "", "container": "", "rows": 0, "loaded": False}]}
        self.assertIsNone(Modern.grid_rows(data, {"name": "G"}))

    def test_unconfirmed_empty_grid_is_flagged_in_the_read(self):
        class Tab:
            network = False

        class Ui:
            async def wait(self, collect, done, **kwargs):
                return await collect(), False

        sample = {"busy": False, "rows": [], "empty": False}
        grid = Grid(Ui())

        async def read_once(*args, **kwargs):
            return dict(sample)

        grid.read_once = read_once
        result = asyncio.run(grid.read_ready(Tab(), "b", {}, {}))
        self.assertTrue(result["unconfirmed_empty"])


class FallbackTests(unittest.TestCase):
    def test_fallback_tools_are_published_with_guards(self):
        args = validate_arguments("press_control", {"tab_id": "t", "screen_id": "AB123456", "label": "OK", "role": "button"})
        self.assertEqual(args["role"], "button")
        self.assertEqual(validate_arguments("read_visible", {"tab_id": "t"})["scope"], "screen")
        with self.assertRaises(OperationError):
            validate_arguments("press_control", {"tab_id": "t", "screen_id": "AB123456", "label": "OK", "role": "div"})

    def test_failure_of_a_specialized_tool_names_the_fallback(self):
        from acumatica_proxy.server import Application

        async def set_field(tab_id):
            raise OperationError("unsupported_editor", "x")

        app = Application({"set_field": set_field}, lambda: {}, evidence=Evidence())
        reply = asyncio.run(app.invoke("b" * 32, "set_field", {"tab_id": "t"}, 5))
        self.assertIn("set_field(visible_editor=true)", reply["error"]["fallback"])

    def test_read_only_tab_refuses_an_unsafe_press(self):
        ui = make_modern(action_policy={"profile": "read_only"})
        ui.tab = Browser(None, True).tab
        async def current_base(tab):
            return "http://example.test/"

        context = dict.fromkeys(("tenant", "company", "branch"))
        reference = {"tab_id": ui.tab("t").id, "screen_id": "AB123456", "base_url": "http://example.test/", "context": context}

        async def snapshot(tab, base, *, track_operation=False):
            return {"state": "ready", "screen_id": "AB123456", "record_ref": None, "context": context}

        async def read(*args, **kwargs):
            return {"state": "ready", "point": {"x": 1, "y": 2},
                    "action": {"name": "Save", "scope": "form", "aliases": []}}

        ui.current_base, ui.snapshot, ui.read = current_base, snapshot, read
        with self.assertRaises(OperationError) as error:
            asyncio.run(ui.press_control("t", "AB123456", "Save", screen_ref=reference))
        self.assertEqual(error.exception.details["code"], "read_only_tab")

    def test_policy_denial_applies_to_a_pressed_caption(self):
        ui = make_modern(action_policy={"profile": "edit"})
        with self.assertRaises(OperationError) as error:
            asyncio.run(ui.press_control("t", "AB123456", "Release"))
        self.assertEqual(error.exception.details["code"], "action_restricted")


if __name__ == "__main__":
    unittest.main()

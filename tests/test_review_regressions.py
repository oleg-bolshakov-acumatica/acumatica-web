import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from acumatica_contract import OperationError, json_bytes
from acumatica_proxy.browser import Browser
from acumatica_proxy.grid import Grid
from acumatica_proxy.modern import Modern
from acumatica_proxy.server import Application
from acumatica_proxy.sites import Sites
from scripts import benchmark
from tests.test_modern_workflow import BASE, CONTEXT


class ActionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.browser = Browser(None, True)
        self.tab = self.browser.tab("page")
        self.tab.click = AsyncMock()
        self.tab.observe_network = AsyncMock()
        self.ui = Modern(SimpleNamespace(), SimpleNamespace(data={"action_policy": {"deny": ["Release"]}}))
        self.ui.tab = lambda _: self.tab
        self.ui.current_base = AsyncMock(return_value=BASE)
        self.ref = {"tab_id": self.tab.id, "screen_id": "AA100000", "base_url": BASE, "context": CONTEXT}
        self.before = {"state": "ready", "screen_id": "AA100000", "context": CONTEXT, "ref": self.ref,
                       "record_ref": None, "errors": [], "save_enabled": False, "fields": [{
                           "name": "Status", "value": "Open", "view": "Doc", "container": "Header", "label": "Status"}]}
        self.ui.read = AsyncMock(return_value={
            "state": "ready", "point": {"x": 1, "y": 2}, "action": {"name": "Apply", "scope": "form", "aliases": []}})

    async def invoke(self, after):
        self.ui.snapshot = AsyncMock(side_effect=[self.before, after])
        return await self.ui.invoke_action(self.tab.id, "AA100000", "Apply", screen_ref=self.ref,
                                           expect={"field": "Status", "value": "Closed"})

    async def test_terminal_state_cannot_confirm_postcondition(self):
        result = await self.invoke({"state": "login_required"})
        self.assertEqual((result["state"], result["outcome"]), ("login_required", "unknown"))
        self.tab.click.assert_awaited_once()

    async def test_only_the_same_context_confirms_the_observed_change(self):
        after = {**self.before, "fields": [{**self.before["fields"][0], "value": "Closed"}]}
        self.assertEqual((await self.invoke(after))["state"], "confirmed")
        result = await self.invoke({**after, "context": {**CONTEXT, "branch": "Another"}})
        self.assertEqual((result["state"], result["outcome"]), ("observed_transition", "unknown"))

    async def test_localized_alias_cannot_authorize_denied_command(self):
        self.ui.snapshot = AsyncMock(return_value=self.before)
        self.ui.read.return_value["action"] = {"name": "Release", "scope": "form", "aliases": ["Freigeben"]}
        for tool, target in ((self.ui.invoke_action, "command"), (self.ui.press_control, "label")):
            with self.assertRaises(OperationError) as error:
                await tool(self.tab.id, "AA100000", screen_ref=self.ref, **{target: "Freigeben"})
            self.assertEqual(error.exception.details["code"], "action_restricted")
        self.tab.click.assert_not_awaited()

    async def test_read_only_switch_precedes_later_dispatch_and_survives_new_attachment(self):
        async with self.tab.lock:
            mode = asyncio.create_task(self.ui.set_tab_mode(self.tab.id, "read_only"))
            edit = asyncio.create_task(self.ui.set_field(self.tab.id, {}, "example"))
            await asyncio.sleep(0)
        self.assertEqual((await mode)["mode"], "read_only")
        with self.assertRaises(OperationError) as error:
            await edit
        self.assertEqual(error.exception.details["code"], "read_only_tab")
        self.browser.tabs.clear()
        with self.assertRaises(OperationError) as error:
            self.ui.require_write(self.tab.id, self.browser.tab("page"))
        self.assertEqual(error.exception.details["code"], "read_only_tab")

    async def test_old_reference_is_rejected_if_branch_changes_with_same_key(self):
        ref = {**self.ref, "name": "Status", "record_key": {"Ref": "SAME"}}
        before = {**self.before, "context": {**CONTEXT, "branch": "Another"},
                  "key_fields": ["Ref"], "record": {"Ref": "SAME"}}
        with self.assertRaises(OperationError) as error:
            self.ui.guard_reference(self.tab, BASE, before, ref, for_write=True)
        self.assertEqual(error.exception.details["code"], "stale_reference")

    def dialog(self):
        dialog = {**self.before, "dialog": "Select Lines", "dialog_ref": "dialog-1", "dialog_id": "lines"}
        self.ui.snapshot = AsyncMock(return_value=dialog)
        self.ui.read.return_value.update(dialog_result="ok",
                                         action={"name": "Apply", "scope": "dialog", "aliases": []})
        return dialog

    async def test_dialog_close_waits_after_a_data_change(self):
        dialog = self.dialog()

        async def watch(_, done, *, seconds):
            self.assertGreater(seconds, 2.5)
            self.assertFalse(done({**dialog, "save_enabled": True}))
            closed = {**dialog, "dialog": None, "dialog_ref": None, "save_enabled": True}
            self.assertTrue(done(closed))
            return closed, True

        self.ui.wait = watch
        result = await self.ui.invoke_action(self.tab.id, "AA100000", "Apply", scope="dialog", screen_ref=self.ref)
        self.assertEqual(result["state"], "observed_transition")
        self.assertIsNone(result["dialog"])
        self.assertEqual(self.ui.read.await_args.kwargs["expectedDialogRef"], "dialog-1")
        self.tab.click.assert_awaited_once()

    async def test_dialog_timeout_exposes_work_after_one_fallback_click(self):
        dialog = self.dialog()
        self.tab.network.add("site-request")
        editors = [{"grid": "Lines", "focused": False}]
        self.ui.wait = AsyncMock(return_value=({**dialog, "grid_editors": editors}, False))
        result = await self.ui.press_control(self.tab.id, "AA100000", "Apply", role="button", screen_ref=self.ref)
        self.assertEqual((result["state"], result["outcome"]), ("dialog_still_open", "unknown"))
        self.assertEqual(result["pending_client_work"], {
            "visible_grid_editors": editors, "active_site_requests": 1, "pending_dialog_command": "Apply",
        })
        replay = await self.ui.invoke_action(self.tab.id, "AA100000", "Apply", scope="dialog", screen_ref=self.ref)
        self.assertEqual((replay["state"], replay["outcome"]), ("dialog_reply_pending", "unknown"))
        self.tab.click.assert_awaited_once()
        self.assertIsNone(self.ui.observe_dialog_reply(self.tab, {**dialog, "dialog_ref": "dialog-2"}))


class GridTests(unittest.IsolatedAsyncioTestCase):
    async def test_checkbox_updates_once_and_reuses_same_dialog_reference(self):
        tab = SimpleNamespace(id="t", lock=asyncio.Lock(), draft=None, network=set(),
                              observe_network=AsyncMock(), click=AsyncMock(), observed_dirty=None)
        before = {"state": "ready", "errors": [], "dialog": "Select Lines", "dialog_ref": "dialog-1",
                  "screen_id": "AA100000", "context": CONTEXT}
        target = {**before, "busy": False, "matches": 1, "column": "Selected", "row_index": 1,
                  "value": False, "row_values": {"ID": "A", "Selected": False}, "editor": "check-box",
                  "cell_point": {"x": 1, "y": 2}, "read_only": False}
        after = {**target, "value": True, "row_values": {"ID": "A", "Selected": True}, "cell_point": None}
        ui = Modern(None, SimpleNamespace(data={}))
        ui.tab = lambda _: tab
        ui.require_write = lambda *args: None
        ui.current_base = AsyncMock(return_value=BASE)
        ui.snapshot = AsyncMock(return_value=before)
        ui.read = AsyncMock(side_effect=[target, target, after, after])
        grid = Grid(ui)
        ref = {"tab_id": tab.id, "base_url": BASE, "screen_id": "AA100000", "context": CONTEXT,
               "name": "Lines", "dialog_ref": "dialog-1"}
        edit = {"tab_id": tab.id, "grid_ref": ref, "column": "Selected", "value": True, "key": {"ID": "A"}}
        result = await grid.set_grid_cell(**edit)
        self.assertEqual((result["state"], result["value"]), ("updated", True))
        self.assertEqual(result["changed_cells"], {"Selected": {"previous": False, "value": True}})
        self.assertEqual((await grid.set_grid_cell(**edit))["state"], "unchanged")
        tab.click.assert_awaited_once_with(target["cell_point"])
        self.assertIsNone(tab.observed_dirty)
        self.assertTrue(all(call.kwargs["expectedGridDialog"] == "dialog-1" for call in ui.read.await_args_list))

        ui.snapshot.return_value = {**before, "dialog_ref": "dialog-2"}
        with self.assertRaises(OperationError) as reopened:
            await grid.set_grid_cell(**edit)
        self.assertEqual(reopened.exception.details["code"], "stale_reference")
        tab.click.assert_awaited_once()

    async def test_checkbox_click_with_unobserved_result_is_not_retried(self):
        tab = SimpleNamespace(lock=asyncio.Lock(), observe_network=AsyncMock(), click=AsyncMock(), network=set())
        before = {"state": "ready", "errors": []}
        target = {**before, "busy": False, "matches": 1, "column": "Selected", "value": True,
                  "row_values": {"ID": "A", "Selected": True}, "editor": "check-box",
                  "cell_point": {"x": 1, "y": 2}}
        ui = Modern(None, SimpleNamespace(data={}))
        ui.tab = lambda _: tab
        ui.require_write = lambda *args: None
        ui.read = AsyncMock(return_value=target)
        ui.wait = AsyncMock(return_value=(target, False))
        grid = Grid(ui)
        grid.observed = AsyncMock(return_value=(BASE, before, {}))
        result = await grid.set_grid_cell("t", {}, "Selected", False, key={"ID": "A"})
        self.assertEqual((result["state"], result["outcome"]), ("grid_edit_unconfirmed", "unknown"))
        tab.click.assert_awaited_once_with(target["cell_point"])

    async def test_unsettled_grid_retains_coverage_when_aggregated(self):
        grid = Grid(None)
        grid.read_grid = AsyncMock(return_value={"columns": [], "rows": [], "coverage": "rendered_rows",
                                                  "empty_confirmed": False, "coverage_reason": "not_confirmed_empty"})
        snapshot = {"fields": [], "ref": {"tab_id": "t", "screen_id": "AA100000"},
                    "grids": [{"name": "Grid", "label": "Lines", "view": "", "container": "Main", "section_owner": "Tab"}]}
        header = await grid.section("t", snapshot, 10, header=True)
        section = await grid.section("t", snapshot, 10, header=False)
        self.assertEqual(header["grids"], [])
        self.assertEqual(section["grids"][0]["coverage_reason"], "not_confirmed_empty")
        self.assertFalse(section["grids"][0]["empty_confirmed"])

    async def test_reordered_grid_is_reread_by_business_key(self):
        tab = SimpleNamespace(lock=asyncio.Lock(), observe_network=AsyncMock(), enter_text=AsyncMock(),
                              key=AsyncMock(), network=set())
        before = {"state": "ready", "errors": []}
        target = {**before, "busy": False, "matches": 1, "column": "Qty", "row_index": 0, "value": "1",
                  "row_values": {"ID": "A", "Qty": "1"}, "edit_point": {"x": 1, "y": 2}, "editor": "text"}
        after = {**target, "row_index": 1, "edit_point": None, "value": "2", "row_values": {"ID": "A", "Qty": "2"}}
        ui = Modern(None, SimpleNamespace(data={}))
        ui.tab = lambda _: tab
        ui.require_write = lambda *args: None
        ui.read = AsyncMock(side_effect=[target, target, after])
        grid = Grid(ui)
        grid.observed = AsyncMock(return_value=(BASE, before, {}))
        result = await grid.set_grid_cell("t", {}, "Qty", "2", key={"ID": "A"})
        self.assertEqual((result["state"], result["row_index"]), ("updated", 1))
        for call in ui.read.await_args_list:
            self.assertEqual(call.kwargs["key"], {"ID": "A"})
            self.assertIsNone(call.kwargs["rowIndex"])

    async def test_standard_grid_commits_and_recovers_a_replaced_row_by_rendered_key(self):
        tab = SimpleNamespace(lock=asyncio.Lock(), observe_network=AsyncMock(), enter_text=AsyncMock(),
                              key=AsyncMock(), network=set())
        before = {"state": "ready", "errors": []}
        target = {**before, "busy": False, "matches": 1, "column": "Amount", "row_index": 0, "value": "1.00",
                  "row_values": {"Amount": "1.00"}, "edit_point": {"x": 1, "y": 2}, "editor": "qp-number-editor",
                  "standard_grid_editor": True, "grid_editor_open": True, "row_render_id": "row-a",
                  "rendered_key": "A", "unique_rendered_key": True}
        after = {**target, "row_index": 1, "row_render_id": "row-b", "edit_point": None, "grid_editor_open": False,
                 "value": "3,000.00", "row_values": {"Amount": "3,000.00"}}
        ui = Modern(None, SimpleNamespace(data={}))
        ui.tab = lambda _: tab
        ui.require_write = lambda *args: None
        ui.read = AsyncMock(side_effect=[target, target, after])
        grid = Grid(ui)
        grid.observed = AsyncMock(return_value=(BASE, before, {}))
        result = await grid.set_grid_cell("t", {}, "Amount", "3000", row_index=0, row_id="observed-row")
        self.assertEqual((result["state"], result["row_index"], result["value"]), ("updated", 1, "3,000.00"))
        tab.key.assert_awaited_once_with("Enter", modifiers=2)
        self.assertEqual([call.kwargs["reconcileRow"] for call in ui.read.await_args_list], [False, False, True])

    async def test_budget_keeps_grid_coverage_and_metrics_when_row_is_too_wide(self):
        width = 25
        data = {"columns": [f"Cell{i}" for i in range(width)], "coverage": "requested_range",
                "rows": [{"values": {f"Cell{i}": "x" * 380 for i in range(width)}}]}
        app = Application({"read_grid": AsyncMock(return_value=data)}, lambda: {}, include_metrics=True)
        reply = await app.invoke("a" * 32, "read_grid", {"max_bytes": 1000}, 5)
        result = reply["result"]
        self.assertLessEqual(len(json_bytes(result)), 1000)
        self.assertTrue(result["truncated"])
        self.assertFalse(result["empty_confirmed"])
        self.assertEqual(result["coverage_reason"], "response_budget")
        self.assertIn("metrics", result)


class SearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_partial_caption_never_opens(self):
        tab = SimpleNamespace(lock=asyncio.Lock(), dialog=None, command=AsyncMock(), enter_text=AsyncMock(),
                              click=AsyncMock(), key=AsyncMock())
        sites = Sites(SimpleNamespace(get_tab=lambda _: tab), SimpleNamespace(data={}))
        sites.probe = AsyncMock(return_value={"base_url": BASE, "login_state": "signed_in"})
        search_input = {"point": {"x": 1, "y": 2}, "has_value": False}
        search_results = {"state": "observed", "exact_count": 0, "truncated": False, "results": [
            {"caption": "Projects", "screen_id": "AA100000", "point": {"x": 2, "y": 3}}]}
        with patch("acumatica_proxy.sites.observe", new=AsyncMock(side_effect=[search_input, search_results, {}])):
            result = await sites.find_screen("t", query="Project", open=True)
        self.assertEqual(result["state"], "candidate")
        tab.click.assert_not_awaited()


class BenchmarkTests(unittest.TestCase):
    def test_grid_benchmark_uses_the_shared_control_reference(self):
        ref = {"tab_id": "t", "screen_id": "AA100000", "base_url": BASE, "context": CONTEXT}
        calls = []

        class FixtureSession:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def tool(self, name, **args):
                calls.append((name, args))
                if name == "inspect_screen":
                    return {"state": "ready", "ref": ref, "grids": [{"name": "Lines", "view": "", "container": "Main"}]}
                return {"rows": list(range(50))} if name == "read_grid" else {"state": "ok"}

        with (patch("scripts.benchmark.Config", return_value=SimpleNamespace(timeout=2)),
              patch("scripts.benchmark.StdioSession", return_value=FixtureSession()),
              patch("sys.argv", ["benchmark", "--tab-id", "t", "--grid", "Lines", "--runs", "2"]),
              patch("builtins.print") as output):
            benchmark.main()
        grids = [args["grid_ref"] for name, args in calls if name == "read_grid"]
        self.assertEqual(grids, [{**ref, "name": "Lines", "view": "", "container": "Main"}] * 3)
        self.assertIn('"returned_rows":{"p50":50,"p95":50}', output.call_args.args[0])

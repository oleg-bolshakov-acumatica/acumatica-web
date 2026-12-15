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

    async def test_observation_failure_preserves_dispatched_click(self):
        self.ui.snapshot = AsyncMock(side_effect=[self.before, OperationError("tab_closed", "The tab closed.")])
        result = await self.ui.invoke_action(self.tab.id, "AA100000", "Apply", screen_ref=self.ref)
        self.assertEqual((result["state"], result["outcome"]), ("action_unconfirmed", "unknown"))
        self.assertEqual(result["dispatch"]["click"], "sent")
        self.assertEqual(result["pending_client_work"]["recent_command_dispatch"], {"command": "Apply", "click": "sent"})
        self.tab.click.assert_awaited_once()

    async def test_action_returns_only_children_opened_from_its_own_tab(self):
        self.ui.snapshot = AsyncMock(return_value=self.before)
        url = BASE + "Main?ScreenId=AA200000"
        def opened(_):
            for target, opener, address in (("matching", self.tab.target_id, url),
                                            ("unrelated", "another-tab", url),
                                            ("external", self.tab.target_id, "https://unrelated.test/")):
                self.browser.event(None, "Target.targetCreated", {"targetInfo": {"targetId": target, "type": "page",
                                                                                  "openerId": opener, "url": address}})

        self.tab.click.side_effect = opened
        result = await self.ui.invoke_action(self.tab.id, "AA100000", "Apply", screen_ref=self.ref)
        self.assertEqual(result["navigation"], "child_observed")
        self.assertEqual(result["opened_tabs"], [{"tab_id": self.browser.tab("matching").id, "state": "loading"}])

    async def test_pending_field_expectation_includes_observed_operation(self):
        active = {**self.before, "processing_visible": True}
        self.ui.snapshot = AsyncMock(side_effect=[self.before, active])
        before = {"observation_id": "previous", "observations": []}
        after = {"observation_id": "running", "observations": [{"status": "in_progress"}]}
        self.ui.action_operation = AsyncMock(side_effect=[before, after])
        result = await self.ui.invoke_action(self.tab.id, "AA100000", "Apply", screen_ref=self.ref,
                                             expect={"field": "Status", "value": "Closed"})
        self.assertEqual(result["state"], "expectation_not_observed")
        self.assertEqual(result["operation"]["observation_id"], "running")
        self.tab.click.assert_awaited_once()

    async def test_popup_dismissal_checks_the_reference_and_uses_one_escape(self):
        screen = {**self.before, "overlays": [{"ref": "owned", "dismissible": True}]}
        self.ui.snapshot = AsyncMock(return_value=screen)
        self.ui.read = AsyncMock(side_effect=[{"state": "ready", "popup": True, "escape": True},
                                              {"state": "ready", "popup": False}])
        self.tab.key = AsyncMock()
        with self.assertRaises(OperationError) as error:
            await self.ui.press_control(self.tab.id, "AA100000", "other", role="popup", screen_ref=self.ref)
        self.assertEqual(error.exception.details["code"], "popup_unavailable")
        result = await self.ui.press_control(self.tab.id, "AA100000", "owned", role="popup", screen_ref=self.ref)
        self.assertEqual(result["state"], "popup_closed")
        self.tab.key.assert_awaited_once_with("Escape")

    async def test_dialog_close_keeps_revealed_parent_validation_separate(self):
        screen_ref = {**self.ref, "dialog_ref": "dialog-a"}
        start = {**self.before, "dialog": "Options", "dialog_ref": "dialog-a", "ref": screen_ref}
        background_error = {"field": "Header", "message": "Existing validation"}
        closed = {**self.before, "errors": [background_error]}
        self.ui.snapshot = AsyncMock(side_effect=[start, closed])
        self.ui.read = AsyncMock(return_value={"state": "ready", "dialog": "Options", "dialog_result": "cancel",
                                              "point": {"x": 1, "y": 2},
                                              "action": {"name": "Cancel", "scope": "dialog", "aliases": []}})
        result = await self.ui.invoke_action(self.tab.id, "AA100000", "Cancel", scope="dialog", screen_ref=screen_ref)
        self.assertEqual(result["state"], "observed_transition")
        self.assertEqual(result["resulting_scope_validation"]["errors"], [background_error])

    async def test_dirty_draft_cannot_be_adopted_or_discarded_with_a_different_reference(self):
        current = {**self.ref, "key": {"Doc.Ref": "<NEW>"}}
        self.ui.snapshot = AsyncMock(return_value={**self.before, "tab_id": self.tab.id, "dirty": True, "new_record": True,
                                                  "record_ref": current})
        result = await self.ui.new_record(self.tab.id)
        self.assertEqual(result["state"], "unsaved_changes")
        self.tab.command = AsyncMock()
        with self.assertRaises(OperationError) as error:
            await self.ui.open_screen(self.tab.id, "AA100000", refresh=True, discard_changes=True,
                                      record_ref={**current, "key": {"Doc.Ref": "OTHER"}})
        self.assertEqual(error.exception.details["code"], "record_context_changed")
        self.tab.command.assert_not_awaited()

    async def test_explicit_discard_accepts_its_own_beforeunload(self):
        cleared = asyncio.Event()

        async def chrome(method, params=None):
            if method == "Page.reload":
                self.tab.dialog = "beforeunload"
                self.tab.notify_lifecycle()
                await cleared.wait()
            else:
                self.assertEqual(method, "Page.handleJavaScriptDialog")
                self.assertEqual(params, {"accept": True})
                self.tab.dialog = None
                cleared.set()

        self.tab.command = AsyncMock(side_effect=chrome)
        self.assertTrue(await self.ui.reload_discard(self.tab, self.tab.navigation_epoch))
        self.assertEqual([call.args[0] for call in self.tab.command.await_args_list],
                         ["Page.reload", "Page.handleJavaScriptDialog"])

    async def test_explicit_discard_waits_for_chrome_to_close_accepted_dialog(self):
        current = {**self.ref, "key": {"Doc.Ref": "<NEW>"}}
        after = {**self.before, "tab_id": self.tab.id, "busy": False}
        self.ui.snapshot = AsyncMock(side_effect=[{**after, "record_ref": current, "dirty": True}, after])
        self.ui.read = AsyncMock(return_value=after)

        def finish_reload():
            self.tab.dialog = None
            self.tab.navigation_epoch += 1

        async def chrome(method, params=None):
            if method == "Page.reload":
                self.tab.dialog = "beforeunload"
                self.tab.notify_lifecycle()
            else:
                self.assertEqual((method, params), ("Page.handleJavaScriptDialog", {"accept": True}))
                asyncio.get_running_loop().call_later(0.01, finish_reload)

        self.tab.command = AsyncMock(side_effect=chrome)
        result = await self.ui.open_screen(self.tab.id, "AA100000", refresh=True,
                                           discard_changes=True, record_ref=current)
        self.assertEqual((result["state"], result["discarded_changes"]), ("ready", True))
        self.assertEqual([call.args[0] for call in self.tab.command.await_args_list],
                         ["Page.reload", "Page.handleJavaScriptDialog"])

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


class FieldFocusTests(unittest.IsolatedAsyncioTestCase):
    async def test_deferred_choice_commits_in_its_own_control_before_waiting_for_close(self):
        ui = Modern(None, SimpleNamespace(data={}))
        tab = SimpleNamespace(click=AsyncMock(), key=AsyncMock())
        ready = {"state": "ready", "control_ref": "condition"}
        opener, option = {"x": 1, "y": 2}, {"x": 3, "y": 4}
        observe = AsyncMock(side_effect=[
            {**ready, "opener": opener},
            {**ready, "open": True, "anchors": 1, "point": option, "display": "Is Greater Than"},
            {**ready, "open": True, "selected": True, "focused": True, "shown": "Is Between"},
            {**ready, "open": True, "selected": True, "focused": True, "shown": "Is Greater Than"},
            {**ready, "selected": True, "committed": True},
            {**ready, "selected": True, "shown": "Is Greater Than"},
        ])
        result, unchanged = await ui.choose_option(tab, observe, "filter_operator_unavailable",
                                                    allow_dialog=True, commit=True)
        self.assertEqual(result["shown"], "Is Greater Than")
        self.assertFalse(unchanged)
        self.assertEqual([call.args for call in observe.await_args_list], [(), (), (), (), ("condition",), ()])
        self.assertEqual([call.args for call in tab.click.await_args_list], [(opener,), (option,)])
        tab.key.assert_not_awaited()

    async def test_stable_blank_form_exposes_ref_for_key_navigation_only(self):
        ui = Modern(None, SimpleNamespace(data={}))
        tab = Browser(None, True).tab("page")
        key = {"name": "Ref", "view": "Doc", "container": "Header", "label": "Reference",
               "role": "text", "value": ""}
        ui.read = AsyncMock(return_value={"state": "ready", "screen_id": "AA100000", "context": CONTEXT,
                                          "record": {}, "key_fields": ["Doc.Ref"], "blank_candidate": True,
                                          "fields": [key]})
        observed = await ui.snapshot(tab, BASE)
        self.assertEqual(observed["form"], "blank")
        self.assertIsNone(observed["record_ref"])
        self.assertEqual(ui.guard_reference(tab, BASE, observed, observed["ref"],
                                            for_write=True, allow_blank=True)["expectedKey"], None)
        with self.assertRaises(OperationError) as error:
            ui.guard_reference(tab, BASE, observed, observed["ref"], for_write=True)
        self.assertEqual(error.exception.details["code"], "record_settling")

    async def test_undelivered_text_cannot_report_updated_from_display_alone(self):
        ui = Modern(None, SimpleNamespace(data={}))
        tab = Browser(None, True).tab("page")
        tab.key = AsyncMock()
        tab.observe_network = AsyncMock()
        ui.tab = lambda _: tab
        ui.current_base = AsyncMock(return_value=BASE)
        field = {"name": "Date", "view": "Doc", "container": "Header", "label": "Date", "role": "text",
                 "value": "12/14/2026"}
        screen = {"state": "ready", "screen_id": "AA100000", "context": CONTEXT, "fields": [field],
                  "errors": [], "busy": False, "record_ref": None}
        after = {**screen, "fields": [{**field, "value": "12/15/2026"}]}
        ui.snapshot = AsyncMock(side_effect=[screen, after, after, after, after])
        ui.field_target = AsyncMock(return_value={**field, "state": "ready", "editor": "text",
                                                 "point": {"x": 1, "y": 2}})
        ui.guarded_text = AsyncMock(return_value=False)
        result = await ui.set_field(tab.id, field, "12/15/2026")
        self.assertEqual((result["state"], result["outcome"]), ("edit_unconfirmed", "unknown"))
        self.assertTrue(ui.guarded_text.await_args.kwargs["commit"])
        tab.key.assert_not_awaited()

    async def test_focus_reset_after_select_all_prevents_native_input(self):
        ui = Modern(None, SimpleNamespace(data={}))
        point = {"x": 1, "y": 2}
        target = {"state": "ready", "point": point, "editor_ref": "description"}
        focused = {"state": "ready", "focused": True}
        lost = {"state": "ready", "focused": False}
        observe = AsyncMock(side_effect=[focused, lost, target, focused, lost])
        tab = SimpleNamespace(click=AsyncMock(), key=AsyncMock(), replace_text=AsyncMock())
        with self.assertRaises(OperationError) as failure:
            await ui.guarded_text(tab, BASE, target, "Test description", observe)
        self.assertEqual(failure.exception.details["code"], "field_focus_unconfirmed")
        self.assertEqual(failure.exception.details["outcome"], "not_applied")
        tab.replace_text.assert_not_awaited()

    async def test_native_input_guard_blocks_commit_after_focus_change(self):
        ui = Modern(None, SimpleNamespace(data={}))
        ui.read = AsyncMock(return_value={"state": "observed", "focused": False, "blocked": True})
        target = {"state": "ready", "point": {"x": 1, "y": 2}, "editor_ref": "description"}
        observe = AsyncMock(side_effect=[{"state": "ready", "focused": True}, {"state": "ready", "armed": True}])
        tab = SimpleNamespace(click=AsyncMock(), key=AsyncMock(), replace_text=AsyncMock())
        self.assertFalse(await ui.guarded_text(tab, BASE, target, "Test description", observe))
        tab.replace_text.assert_awaited_once_with("Test description")
        self.assertEqual(ui.read.await_args.kwargs["token"], observe.await_args.args[0]["arm"])

    async def test_changed_key_is_reported_before_waiting_for_the_description(self):
        ui = Modern(None, SimpleNamespace(data={}))
        key = {"name": "Ref", "view": "Doc", "container": "Header", "label": "Reference",
               "role": "text", "value": "<NEW>"}
        description = {**key, "name": "Description", "label": "Description", "value": ""}
        before = {"state": "ready", "screen_id": "AA100000", "context": CONTEXT, "key_fields": ["Doc.Ref"],
                  "fields": [key, description], "errors": []}
        after = {**before, "fields": [{**key, "value": "Test description"}, description]}
        ui.snapshot = AsyncMock(return_value=after)
        tab = SimpleNamespace(id="t")
        result = await ui.finish_edit(tab, BASE, before, description, "Test description", watch_key=True)
        self.assertEqual(result["state"], "edit_misdirected")
        self.assertEqual(result["changed_fields"][0]["name"], "Ref")
        ui.snapshot.assert_awaited_once()

    async def test_mask_decoration_does_not_change_canonical_draft_identity(self):
        ui = Modern(None, SimpleNamespace(data={}))
        key = {"name": "Ref", "view": "Doc", "container": "Header", "label": "Reference",
               "role": "text", "value": "<NEW>_____"}
        template = {**key, "name": "Template", "label": "Template", "value": ""}
        before = {"state": "ready", "screen_id": "AA100000", "context": CONTEXT, "key_fields": ["Doc.Ref"],
                  "record": {"Doc.Ref": "<NEW>"}, "fields": [key, template], "errors": [], "busy": False}
        after = {**before, "fields": [{**key, "value": "<NEW>"}, {**template, "value": "STANDARD"}]}
        ui.snapshot = AsyncMock(return_value=after)
        result = await ui.finish_edit(SimpleNamespace(id="t", network=set()), BASE, before, template,
                                      "STANDARD", watch_key=True)
        self.assertEqual(result["state"], "updated")


class GridTests(unittest.IsolatedAsyncioTestCase):
    async def test_applied_filter_waits_for_its_own_dialog_to_close(self):
        tab = SimpleNamespace(id="t", lock=asyncio.Lock(), network=set(), active_filters={}, observe_network=AsyncMock())
        ui = Modern(None, SimpleNamespace(data={}))
        ui.tab = lambda _: tab
        grid = Grid(ui)
        grid.observed = AsyncMock(return_value=(BASE, {}, {}))
        grid.apply_column_filter = AsyncMock(return_value=("Amount", "column-filter"))
        empty = {"state": "ready", "rows": [], "total": 0, "empty": True}
        grid.read_once = AsyncMock(return_value={**empty, "columns": [{"name": "Amount", "filtered": False}]})
        applied = {**empty, "columns": [{"name": "Amount", "filtered": True, "filter_value": "100"}]}
        ref = {"screen_id": "AA100000", "name": "Grid", "view": "", "container": ""}
        condition = {"column": "Amount", "operator": "greater_than", "value": "100"}
        ui.read = AsyncMock(side_effect=[
            {"state": "manual_dialog", "dialog_ref": "column-filter"}, applied, applied,
        ])
        result = await grid.filter_grid(tab.id, ref, condition)
        self.assertEqual((result["state"], result["current_filter"][0]["operator"]), ("filtered", "greater_than"))
        self.assertEqual(ui.read.await_count, 3)

        other_dialog = {"state": "manual_dialog", "dialog_ref": "confirmation"}
        ui.read = AsyncMock(return_value=other_dialog)
        self.assertEqual(await grid.filter_grid(tab.id, ref, condition), other_dialog)
        ui.read.assert_awaited_once()

    async def test_short_grid_at_scroll_end_needs_no_browser_input(self):
        ui = SimpleNamespace(read=AsyncMock(), wait=AsyncMock())
        tab = SimpleNamespace(scroll=AsyncMock(), click=AsyncMock())
        data = {"scroll": {"ref": "viewport", "end": True}, "virtual": True,
                "remaining_rendered": False, "next_page": None}
        self.assertIsNone(await Grid(ui).advance(tab, BASE, {}, {}, data, 25))
        ui.read.assert_not_awaited()
        tab.scroll.assert_not_awaited()

    async def test_virtual_scroll_without_progress_stops_after_one_step(self):
        ui = SimpleNamespace(read=AsyncMock(return_value={"state": "ready", "moved": False}),
                             require_ready=Modern.require_ready)
        data = {"scroll": {"ref": "viewport", "start": 10, "end": False}, "virtual": True,
                "remaining_rendered": False, "next_page": None}
        result = await Grid(ui).advance(SimpleNamespace(), BASE, {}, {}, data, 25)
        self.assertEqual(result["stop_reason"], "scroll_no_progress")
        self.assertEqual(ui.read.await_args.kwargs["scroll_ref"], "viewport")
        ui.read.assert_awaited_once()

    async def test_paged_read_keeps_rows_with_reused_indexes(self):
        tab = SimpleNamespace(id="t", lock=asyncio.Lock(), active_filters={})
        grid = Grid(SimpleNamespace(tab=lambda _: tab))
        grid.observed = AsyncMock(return_value=(BASE, {}, {}))
        common = {"columns": [{"name": "ID", "filtered": False}], "quick_filter": None, "total": 4,
                  "paged": True, "virtual": False, "remaining_rendered": False, "scroll": None}

        def page(first, **extra):
            return {**common, **extra, "rows": [
                {"index": i, "row_id": f"row-{i}", "values": {"ID": str(first + i)}} for i in range(2)]}

        grid.read_ready = AsyncMock(return_value=page(1, next_page=True))
        grid.advance = AsyncMock(return_value=page(3, next_page=False, advanced_page=True))
        ref = {"screen_id": "AA100000", "name": "Grid", "view": "", "container": ""}
        result = await grid.read_grid(tab.id, ref, 4)
        self.assertEqual([row["values"]["ID"] for row in result["rows"]], ["1", "2", "3", "4"])
        self.assertEqual((result["coverage"], result["total_rows"], result["more_rows"]), ("paged_rows", 4, False))
        grid.advance.assert_awaited_once()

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

    async def test_pending_help_reuses_child_from_original_click(self):
        tab = SimpleNamespace(target_id="parent", navigation_epoch=1, lock=asyncio.Lock(), dialog=None,
                              command=AsyncMock(), click=AsyncMock())
        child = SimpleNamespace(target_id="help", opener_id="parent")
        url = BASE + "Help?PageID=topic"
        tab.browser = SimpleNamespace(targets=AsyncMock(side_effect=[[], [], [(child, url)]]))
        sites = Sites(SimpleNamespace(get_tab=lambda _: tab), SimpleNamespace(data={}))
        sites.probe = AsyncMock(return_value={"base_url": BASE, "screen_id": "AA100000", "login_state": "signed_in"})
        found = {"state": "help_topic_found", "article_revision": "a", "topic_point": {"x": 1, "y": 2}}
        sites.read_help_document = AsyncMock(return_value={"state": "section_observed", "url": url, "title": "Topic"})
        with patch("acumatica_proxy.sites.observe", new=AsyncMock(return_value=found)):
            pending = await sites.get_screen_help("t", topic="Topic", wait_ms=0)
            result = await sites.get_screen_help("t", topic="Topic", wait_ms=1000)
        self.assertEqual((pending["state"], result["state"]), ("help_pending", "section_observed"))
        self.assertEqual(result["url"], url)
        tab.click.assert_awaited_once_with(found["topic_point"])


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

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from acumatica_contract import OperationError, json_bytes
from acumatica_proxy.browser import Browser
from acumatica_proxy.grid import Grid
from acumatica_proxy import modern, request_deadline
from acumatica_proxy.modern import Modern
from acumatica_proxy.server import Application
from acumatica_proxy.sites import Sites
from acumatica_proxy.values import equivalent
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

    async def test_read_only_inherits_to_descendants_before_dispatch(self):
        await self.ui.set_tab_mode(self.tab.id, "read_only")
        for target, opener in (("grandchild", "child"), ("child", self.tab.target_id)):
            self.browser.event(None, "Target.targetCreated", {"targetInfo": {
                "type": "page", "targetId": target, "openerId": opener,
            }})
        for target in ("child", "grandchild"):
            child = self.browser.tab(target)
            with self.assertRaises(OperationError) as failure:
                self.ui.require_write(child.id, child)
            self.assertEqual(failure.exception.details["code"], "read_only_tab")
        unrelated = self.browser.tab("unrelated")
        self.ui.require_write(unrelated.id, unrelated)

    async def test_read_only_cancel_requires_a_clean_verified_form(self):
        reference = {**self.ref, "key": {"Doc.Ref": "A"}}
        self.ui.read = AsyncMock(return_value={
            "state": "ready", "point": {"x": 1, "y": 2},
            "action": {"name": "Cancel", "scope": "form", "aliases": []},
        })
        await self.ui.set_tab_mode(self.tab.id, "read_only")
        self.ui.snapshot = AsyncMock(return_value={**self.before, "record_ref": reference, "dirty": True})
        with self.assertRaises(OperationError) as error:
            await self.ui.invoke_action(self.tab.id, "AA100000", "Cancel", record_ref=reference)
        self.assertEqual(error.exception.details["code"], "read_only_tab")
        self.tab.click.assert_not_awaited()

        self.ui.snapshot = AsyncMock(return_value={**self.before, "record_ref": reference, "dirty": False})
        await self.ui.invoke_action(self.tab.id, "AA100000", "Cancel", record_ref=reference)
        self.tab.click.assert_awaited_once()

    async def test_save_verification_surfaces_a_persisted_grid_mismatch(self):
        reference = {**self.ref, "key": {"Doc.Ref": "A"}}
        saved = {**self.before, "record_ref": reference, "save_enabled": False}
        self.ui.navigate = AsyncMock(return_value=saved)
        self.ui.read = AsyncMock(return_value={"state": "ready", "matches": 1, "value": "29.57"})
        self.ui.track_edit(self.tab, reference, ("cell", "Amount"), {
            "grid": {"name": "Lines"}, "column": "Amount", "key": {"ID": "1"}, "rendered_key": None, "value": "40",
        })
        result = await self.ui.verify_persisted_edits(self.tab, BASE, saved, self.tab.tracked_edits)
        self.assertEqual(result["state"], "save_value_mismatch")
        self.assertEqual(result["differences"], [
            {"grid": "Lines", "column": "Amount", "key": {"ID": "1"}, "expected": "40", "observed": "29.57"},
        ])
        self.ui.navigate.assert_awaited_once_with(self.tab.id, "AA100000", True, refresh_ref=reference, locked=True)

    async def test_save_with_short_remaining_budget_preserves_completion_without_starting_reload(self):
        reference = {**self.ref, "key": {"Doc.Ref": "A"}}
        saved = {**self.before, "record_ref": reference}
        self.ui.navigate = AsyncMock()
        token = request_deadline.set(asyncio.get_running_loop().time() + 2)
        try:
            result = await self.ui.verify_persisted_edits(self.tab, BASE, saved, {"edits": {}})
        finally:
            request_deadline.reset(token)
        self.assertEqual((result["state"], result["verification"], result["record_ref"]),
                         ("save_unconfirmed", "observed_save_completion", reference))
        self.ui.navigate.assert_not_awaited()

    async def test_save_compares_persisted_editor_format_and_reports_unconfirmed_edits(self):
        reference = {**self.ref, "key": {"Doc.Ref": "A"}}
        saved = {**self.before, "record_ref": reference}
        self.ui.navigate = AsyncMock(return_value=saved)
        self.ui.read = AsyncMock(side_effect=[{"state": "ready", "matches": 1, "value": "1,500.00"},
                                              {"state": "ready", "matches": 1, "value": "Old"}])
        common = {"grid": {"name": "Lines"}, "key": {"ID": "1"}, "rendered_key": None}
        self.ui.track_edit(self.tab, reference, ("cell", "Amount"), {
            **common, "column": "Amount", "value": "1500", "editor": "qp-number-editor",
        })
        self.ui.track_edit(self.tab, reference, ("cell", "Label"), {
            **common, "column": "Label", "value": "New", "editor": "text", "pending": True,
        })
        result = await self.ui.verify_persisted_edits(self.tab, BASE, saved, self.tab.tracked_edits)
        self.assertEqual((result["state"], result["verified_edits"]), ("save_unconfirmed", 1))
        self.assertEqual(result["unverified_edits"], [
            {"grid": "Lines", "column": "Label", "key": {"ID": "1"}, "reason": "edit_unconfirmed", "observed": "Old"},
        ])

    async def test_save_verifies_in_the_owning_tab_and_reports_an_unaddressable_row(self):
        reference = {**self.ref, "key": {"Doc.Ref": "A"}}
        saved = {**self.before, "record_ref": reference, "save_enabled": False}
        path = [{"name": "Lines", "container": "DetailsTabs"}]
        self.ui.navigate = AsyncMock(return_value=saved)
        self.ui.select_tab = AsyncMock(return_value={"state": "selected"})
        self.ui.snapshot = AsyncMock(return_value=saved)
        self.ui.read = AsyncMock(return_value={"state": "ready", "matches": 1, "value": "40", "section_path": path})
        for column, key in (("Amount", {"ID": "1"}), ("Note", {})):
            self.ui.track_edit(self.tab, reference, ("cell", column), {
                "grid": {"name": "Lines"}, "column": column, "key": key, "rendered_key": None,
                "value": "40", "section_path": path,
            })
        result = await self.ui.verify_persisted_edits(self.tab, BASE, saved, self.tab.tracked_edits)
        self.ui.select_tab.assert_awaited_once_with(self.tab.id, "AA100000", "Lines", "DetailsTabs", locked=True,
                                                  record_ref=reference)
        self.ui.read.assert_awaited_once()
        self.assertEqual((result["state"], result["verified_edits"]), ("save_unconfirmed", 1))
        self.assertEqual(result["unverified_edits"], [{"grid": "Lines", "column": "Note", "section_path": path,
                                                       "reason": "row_identity_unavailable"}])

    async def test_grid_delete_checks_selection_again_immediately_before_dispatch(self):
        self.ui.snapshot = AsyncMock(return_value=self.before)
        action = {"name": "delete", "scope": "grid", "aliases": ["Delete Row"]}
        verified = {"state": "ready", "row_proof": {"state": "verified", "row_id": "row-a"}}
        self.ui.read = AsyncMock(side_effect=[
            {**verified, "point": {"x": 1, "y": 2}, "action": action},
            {**verified, "point": {"x": 1, "y": 2}, "action": action, "row_proof": {"state": "other_rows_selected"}},
        ])
        target = {"grid_ref": {**self.ref, "name": "Lines"}, "key": {"ID": "A"}}
        with self.assertRaises(OperationError) as error:
            await self.ui.invoke_action(self.tab.id, "AA100000", "delete", scope="grid", screen_ref=self.ref,
                                        row_target=target)
        self.assertEqual(error.exception.details["code"], "grid_row_selection_unverified")
        self.assertEqual(error.exception.details["reason"], "other_rows_selected")
        self.tab.click.assert_not_awaited()

    async def test_visible_grid_delete_without_row_proof_never_dispatches(self):
        self.ui.snapshot = AsyncMock(return_value=self.before)
        self.ui.read = AsyncMock(return_value={"state": "ready", "point": {"x": 1, "y": 2},
            "action": {"name": "delete", "scope": "grid", "aliases": ["Delete Row"]}})
        with self.assertRaises(OperationError) as error:
            await self.ui.press_control(self.tab.id, "AA100000", "Delete Row", "button", screen_ref=self.ref)
        self.assertEqual(error.exception.details["code"], "grid_row_target_required")
        self.tab.click.assert_not_awaited()

    async def test_incomplete_grid_write_reference_reports_argument_paths(self):
        self.ui.snapshot = AsyncMock(return_value=self.before)
        with self.assertRaises(OperationError) as error:
            await Grid(self.ui).observed(self.tab, {"tab_id": self.tab.id, "screen_id": "AA100000", "name": "Lines"},
                                         for_write=True)
        self.assertEqual(error.exception.details["missing"], ["grid_ref.base_url", "grid_ref.context"])

    async def test_cold_wait_retries_initial_observation_and_reports_a_bounded_failure(self):
        self.tab.observe_network.side_effect = [OperationError("cdp_command_failed", "Chrome context changed."), None]
        self.ui.snapshot = AsyncMock(return_value=self.before)
        settled = await self.ui.wait_for(self.tab.id, {"kind": "idle"}, timeout_ms=1000)
        self.assertEqual(settled["state"], "met")
        self.tab.observe_network.side_effect = OperationError("cdp_command_failed", "Chrome context changed.")
        timed_out = await self.ui.wait_for(self.tab.id, {"kind": "idle"}, timeout_ms=80)
        self.assertEqual((timed_out["state"], timed_out["observation_error"]), ("not_met", "cdp_command_failed"))
        self.ui.snapshot.assert_awaited_once()

    async def test_clicked_link_evidence_is_limited_to_read_only_and_the_observed_view(self):
        self.tab.evaluate = AsyncMock(return_value={"state": "ready"})
        self.tab.evaluate_page = AsyncMock(return_value=None)
        self.tab.record_link = {"base": BASE, "epoch": self.tab.navigation_epoch, "network_epoch": self.tab.network_epoch,
                                "proof": {"screen": "AA200000", "view": "new-view", "context": CONTEXT,
                                          "route_keys": [], "column": "Source_Ref", "value": "A"}}
        ui = Modern(None, SimpleNamespace(data={}))
        await ui.read(self.tab, BASE, "snapshot")
        self.assertNotIn('"linked_record":', self.tab.evaluate.await_args.args[0])
        self.browser.restrict_tab(self.tab.target_id)
        await ui.read(self.tab, BASE, "snapshot")
        self.assertIn('"linked_record":', self.tab.evaluate.await_args.args[0])
        self.tab.network_epoch += 1
        await ui.read(self.tab, BASE, "snapshot")
        self.assertNotIn('"linked_record":', self.tab.evaluate.await_args.args[0])

    async def test_application_dirty_state_is_read_in_the_main_world_and_filtered(self):
        self.tab.evaluate = AsyncMock(return_value={"state": "ready"})
        self.tab.evaluate_page = AsyncMock(return_value={"screens": [
            {"url": BASE + "Scripts/Screens/AA100000.html", "dirty": True},
            {"url": BASE + "x", "dirty": "yes"}, "noise", {"dirty": False}], "grids": []})
        ui = Modern(None, SimpleNamespace(data={}))
        await ui.read(self.tab, BASE, "screen_state")
        reader = self.tab.evaluate_page.await_args.args[0]
        self.assertIn("screenIsDirty", reader)
        self.assertTrue(reader.endswith('("http://example.test:30257", {"grids":false,"toolbars":false})'))
        payload = self.tab.evaluate.await_args.args[0]
        self.assertIn('"app_state":[{"url":"' + BASE + 'Scripts/Screens/AA100000.html","dirty":true}]', payload)
        self.assertNotIn('"grid_models"', payload)
        self.tab.evaluate_page.reset_mock()
        await ui.read(self.tab, BASE, "text_guard_status")
        self.tab.evaluate_page.assert_not_awaited()

    async def test_grid_row_identities_are_used_only_when_the_grid_did_not_change_during_the_read(self):
        self.tab.evaluate = AsyncMock(return_value={"state": "ready"})
        grid = {"url": BASE + "Scripts/Screens/AA100000.html", "id": "grid", "count": 2, "rows": ["a1", "b2"]}
        moved = {**grid, "rows": ["c3", "d4"]}
        ui = Modern(None, SimpleNamespace(data={}))
        self.tab.evaluate_page = AsyncMock(side_effect=[{"screens": [], "grids": [grid]}] * 2)
        await ui.read(self.tab, BASE, "grid_cell")
        self.assertEqual(self.tab.evaluate.await_count, 1)
        self.assertIn('"grid_models":[{"url":', self.tab.evaluate.await_args.args[0])
        self.assertIn('"rows":["a1","b2"]', self.tab.evaluate.await_args.args[0])
        self.tab.evaluate.reset_mock()
        self.tab.evaluate_page = AsyncMock(side_effect=[{"screens": [], "grids": [grid]},
                                                        {"screens": [], "grids": [moved]},
                                                        {"screens": [], "grids": [moved]}])
        await ui.read(self.tab, BASE, "grid_cell")
        self.assertEqual(self.tab.evaluate.await_count, 2)
        self.assertIn('"rows":["c3","d4"]', self.tab.evaluate.await_args.args[0])
        self.tab.evaluate.reset_mock()
        self.tab.evaluate_page = AsyncMock(side_effect=[{"screens": [], "grids": [grid]},
                                                        {"screens": [], "grids": [moved]},
                                                        {"screens": [], "grids": [grid]}])
        await ui.read(self.tab, BASE, "grid_cell")
        self.assertEqual(self.tab.evaluate.await_count, 3)
        self.assertNotIn('"grid_models"', self.tab.evaluate.await_args.args[0])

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
        self.assertEqual(result["opened_tabs"], [{"tab_id": self.browser.tab("matching").id, "state": "loading",
                                                  "tab_mode": "write_enabled"}])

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

    async def test_existing_long_run_notice_is_not_attributed_to_a_new_command(self):
        notice = {"source": "longrun", "status": "in_progress", "message": "An earlier command", "elapsed": "00:00:01"}
        visible = {"state": "observed", "screen_id": "AA100000", "observations": [notice]}
        before = {**self.before, "operation": visible}
        after = {**self.before, "operation": {**visible, "observations": [{**notice, "elapsed": "00:00:02"}]}}
        self.ui.snapshot = AsyncMock(side_effect=[before, after])

        async def sample_once(collect, done, **_):
            current = await collect()
            return current, done(current)

        self.ui.wait = sample_once
        result = await self.ui.invoke_action(self.tab.id, "AA100000", "Apply", screen_ref=self.ref)
        self.assertEqual((result["state"], result["outcome"]), ("action_dispatched", "unknown"))
        self.assertNotIn("operation", result)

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

    async def test_existing_beforeunload_stays_on_origin_before_guarded_reload(self):
        reference = {**self.ref, "key": {"Doc.Ref": "A"}}
        before = {**self.before, "tab_id": self.tab.id, "record_ref": reference, "dirty": True, "busy": False}
        after = {**before, "dirty": False}
        self.tab.dialog = "beforeunload"
        self.tab.last_verified_record = (self.tab.navigation_epoch, reference)
        self.tab.unconfirmed_action = {"command": "Leave", "click": "unconfirmed", "sent_at": modern.perf_counter(),
                                       "context": ("AA100000", CONTEXT, reference, self.tab.navigation_epoch)}
        native = {**before, "state": "unsaved_changes", "dialog": "beforeunload", "record_ref": None,
                  "recovery_record_ref": reference}
        self.ui.snapshot = AsyncMock(side_effect=[native, native, before, after])
        self.ui.read = AsyncMock(return_value=after)

        async def chrome(method, params=None):
            self.assertEqual((method, params), ("Page.handleJavaScriptDialog", {"accept": False}))
            self.tab.dialog = None
            self.tab.notify_lifecycle()

        async def reload(*_args):
            self.tab.navigation_epoch += 1
            return True

        self.tab.command = AsyncMock(side_effect=chrome)
        self.ui.reload_discard = AsyncMock(side_effect=reload)
        with self.assertRaises(OperationError) as stale:
            await self.ui.open_screen(self.tab.id, "AA100000", refresh=True, discard_changes=True,
                                      record_ref={**reference, "key": {"Doc.Ref": "B"}})
        self.assertEqual(stale.exception.details["code"], "record_context_changed")
        self.tab.command.assert_not_awaited()
        result = await self.ui.open_screen(self.tab.id, "AA100000", refresh=True, discard_changes=True,
                                           record_ref=reference)
        self.assertTrue(result["discarded_changes"])
        self.assertEqual(result["previous_outcome"], "unknown")
        self.tab.command.assert_awaited_once_with("Page.handleJavaScriptDialog", {"accept": False})
        self.ui.reload_discard.assert_awaited_once()

    async def test_only_exact_authorized_dialog_can_be_abandoned(self):
        reference = {**self.ref, "key": {"Doc.Ref": "<NEW>"}}
        after = {**self.before, "tab_id": self.tab.id, "busy": False}
        before = {**after, "record_ref": reference, "dirty": True, "dialog": "Options", "dialog_ref": "current"}
        self.ui.snapshot = AsyncMock(return_value=before)
        self.tab.pending_dialog_reply = {"ref": "current", "command": "Apply", "errors": []}
        self.tab.command = AsyncMock()
        with self.assertRaises(OperationError) as failure:
            await self.ui.open_screen(self.tab.id, "AA100000", refresh=True,
                                      discard_changes=True, record_ref=reference, abandon_dialog_ref="old")
        self.assertEqual(failure.exception.details["code"], "record_context_changed")
        self.tab.command.assert_not_awaited()

        self.ui.snapshot.return_value = {**before, "processing_active": True}
        with self.assertRaises(OperationError) as failure:
            await self.ui.open_screen(self.tab.id, "AA100000", refresh=True,
                                      discard_changes=True, record_ref=reference, abandon_dialog_ref="current")
        error = OperationError.from_details(failure.exception.details).details
        self.assertEqual((error["code"], error["processing"]), ("busy", True))
        self.assertEqual(error["pending_client_work"], {"pending_dialog_command": "Apply"})
        self.tab.command.assert_not_awaited()

        async def reload(*_args):
            self.tab.navigation_epoch += 1
            return False

        self.ui.reload_discard = AsyncMock(side_effect=reload)
        self.ui.snapshot = AsyncMock(side_effect=[before, after])
        self.ui.read = AsyncMock(return_value=after)
        result = await self.ui.open_screen(self.tab.id, "AA100000", refresh=True,
                                           discard_changes=True, record_ref=reference, abandon_dialog_ref="current")
        self.assertTrue(result["discarded_changes"])
        self.assertTrue(result["pending_reply_abandoned"])
        self.assertEqual(result["previous_outcome"], "unknown")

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
        ui.read = AsyncMock(return_value={})
        point = {"x": 1, "y": 2}
        target = {"state": "ready", "point": point, "editor_ref": "description"}
        focused = {"state": "ready", "focused": True}
        lost = {"state": "ready", "focused": False}
        armed = {**focused, "armed": True}
        observe = AsyncMock(side_effect=[focused, armed, lost, target, focused, armed, lost])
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
        focused = {"state": "ready", "focused": True}
        observe = AsyncMock(side_effect=[focused, {**focused, "armed": True}, focused])
        tab = SimpleNamespace(click=AsyncMock(), key=AsyncMock(), replace_text=AsyncMock())
        self.assertFalse(await ui.guarded_text(tab, BASE, target, "Test description", observe))
        tab.replace_text.assert_awaited_once_with("Test description")
        self.assertEqual(ui.read.await_args.kwargs["token"], observe.await_args_list[1].args[0]["arm"])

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
    async def test_grid_reads_from_later_pages_disclose_incomplete_coverage(self):
        tab = SimpleNamespace(id="t", lock=asyncio.Lock(), active_filters={}, observe_network=AsyncMock())
        grid = Grid(SimpleNamespace(tab=lambda _: tab))
        grid.observed = AsyncMock(return_value=(BASE, {}, {}))
        grid.read_ready = AsyncMock(return_value={
            "columns": [{"name": "ID", "filtered": False}], "quick_filter": None, "total": 36,
            "paged": True, "page": 6, "next_page": False, "virtual": False, "scroll": None, "empty": False,
            "remaining_rendered": False,
            "rows": [{"index": 0, "row_id": "id", "values": {"ID": "A"}}],
        })
        grid.advance = AsyncMock(return_value=None)
        ref = {"screen_id": "AA100000", "name": "Grid", "view": "", "container": ""}
        result = await grid.read_grid(tab.id, ref, 100)
        self.assertEqual((result["coverage"], result["coverage_reason"], result["start_page"]),
                         ("from_current_position", "earlier_rows_unread", 6))
        self.assertTrue(result["more_rows"])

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

    async def test_new_page_label_alone_does_not_confirm_a_new_window(self):
        ui = SimpleNamespace(read=AsyncMock(return_value={"point": {"x": 1, "y": 1}}),
                             require_point=lambda target, *args, **kwargs: target["point"])
        grid = Grid(ui)
        tab = SimpleNamespace(click=AsyncMock(), network=set())
        first = {"scroll": None, "virtual": False, "remaining_rendered": False, "next_page": True,
                 "page": 1, "busy": False, "rows": [{"values": {"ID": "A"}}]}
        pending = {**first, "page": 2}
        loaded = {**pending, "rows": [{"values": {"ID": "B"}}]}
        grid.read_once = AsyncMock(side_effect=[pending, loaded])

        async def verify(sample, accepts, **kwargs):
            self.assertFalse(accepts(await sample()))
            ready = await sample()
            return ready, accepts(ready)

        ui.wait = verify
        result = await grid.advance(tab, BASE, {}, {}, first, 25)
        self.assertEqual(result, {**loaded, "advanced_page": True})
        tab.click.assert_awaited_once()

    async def test_pager_click_requires_the_same_rendered_control_after_activation(self):
        point = {"x": 1, "y": 1}
        ui = SimpleNamespace(read=AsyncMock(side_effect=[
            {"point": point, "foreground": False, "pager_ref": "original"},
            {"point": point, "foreground": True, "pager_ref": "replacement"},
        ]))
        tab = SimpleNamespace(command=AsyncMock(), click=AsyncMock())
        self.assertFalse(await Grid(ui).press_pager(tab, BASE, {}, {}, "grid_first_page"))
        tab.command.assert_awaited_once_with("Page.bringToFront")
        tab.click.assert_not_awaited()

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
        # The still-resolved row reports the observed cell so the caller can reconcile without a blind retry.
        self.assertIs(result["observed_value"], True)
        self.assertNotIn("row_id", result)

    async def test_unconfirmed_text_cell_reports_observed_value_and_renewed_row(self):
        tab = SimpleNamespace(lock=asyncio.Lock(), observe_network=AsyncMock(), click=AsyncMock(), network=set())
        before = {"state": "ready", "errors": []}
        target = {**before, "busy": False, "matches": 1, "column": "Qty", "value": "0.00", "row_index": 0,
                  "row_id": "r-old", "row_values": {"ID": "A", "Qty": "0.00"}, "editor": "qp-number-editor",
                  "edit_point": {"x": 1, "y": 2}}
        after = {**target, "value": "1,500.50", "row_id": "r-new", "row_values": {"ID": "A", "Qty": "1,500.50"},
                 "edit_point": None}
        ui = Modern(None, SimpleNamespace(data={}))
        ui.tab = lambda _: tab
        ui.require_write = lambda *args: None
        ui.read = AsyncMock(return_value=target)
        ui.guarded_text = AsyncMock(return_value=True)
        async def until_settled(_sample, accepts, **_kwargs):
            with patch("acumatica_proxy.grid.perf_counter", side_effect=[1.0, 1.25]):
                self.assertFalse(accepts(after))
                self.assertTrue(accepts(after))
            return after, True

        ui.wait = until_settled
        grid = Grid(ui)
        grid.observed = AsyncMock(return_value=(BASE, before, {}))
        result = await grid.set_grid_cell("t", {}, "Qty", "1500", key={"ID": "A"})
        self.assertEqual((result["state"], result["outcome"]), ("grid_edit_unconfirmed", "unknown"))
        self.assertEqual((result["observed_value"], result["row_index"], result["row_id"]), ("1,500.50", 0, "r-new"))

    async def test_dispatched_choice_is_reconciled_without_another_selection(self):
        tab = SimpleNamespace(lock=asyncio.Lock(), observe_network=AsyncMock(), network=set())
        before = {"state": "ready", "errors": []}
        target = {**before, "busy": False, "matches": 1, "column": "Choice", "value": "Old", "editor": "qp-drop-down",
                  "row_values": {"ID": "A", "Choice": "Old"}, "edit_point": {"x": 1, "y": 2}, "grid_editor_open": True}
        ui = Modern(None, SimpleNamespace(data={}))
        ui.tab = lambda _: tab
        ui.require_write = lambda *args: None
        ui.read = AsyncMock(return_value=target)
        grid = Grid(ui)
        grid.observed = AsyncMock(return_value=(BASE, before, {}))
        for value in ("New", "Old"):
            with self.subTest(value=value):
                after = {**target, "value": value, "row_values": {"ID": "A", "Choice": value},
                         "edit_point": None, "grid_editor_open": False}
                ui.choose_option = AsyncMock(side_effect=OperationError("grid_option_unresolved", "Option dispatched.", "unknown"))
                ui.wait = AsyncMock(return_value=(after, True))
                result = await grid.set_grid_cell("t", {}, "Choice", "New", key={"ID": "A"})
                ui.choose_option.assert_awaited_once()
                if value == "New":
                    self.assertEqual((result["state"], result["value"]), ("updated", "New"))
                else:
                    self.assertEqual((result["state"], result["observed_value"], result["edit_state"]),
                                     ("grid_edit_unconfirmed", "Old", "cell_unchanged"))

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
        ui.guarded_text = AsyncMock(return_value=True)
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
        ui.guarded_text = AsyncMock(return_value=True)
        grid = Grid(ui)
        grid.observed = AsyncMock(return_value=(BASE, before, {}))
        result = await grid.set_grid_cell("t", {}, "Amount", "3000", row_index=0, row_id="observed-row")
        self.assertEqual((result["state"], result["row_index"], result["value"]), ("updated", 1, "3,000.00"))
        self.assertEqual(ui.guarded_text.await_args.kwargs["finish_key"], "Enter")
        self.assertEqual(ui.guarded_text.await_args.kwargs["modifiers"], 2)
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
    async def test_search_does_not_type_into_the_previously_focused_form(self):
        tab = SimpleNamespace(click=AsyncMock(), key=AsyncMock(), replace_text=AsyncMock())
        input_box = {"state": "ready", "point": {"x": 1, "y": 2}, "editor_ref": "search",
                     "has_value": False, "focused": False}
        with patch("acumatica_proxy.sites.observe", new=AsyncMock(return_value=input_box)):
            with self.assertRaises(OperationError) as failure:
                await Sites.search_text(tab, BASE, "http://example.test:30257", "SCREEN", input_box, "SCREEN")
        self.assertEqual((failure.exception.details["code"], failure.exception.details["outcome"]),
                         ("search_focus_unconfirmed", "not_applied"))
        tab.key.assert_not_awaited()
        tab.replace_text.assert_not_awaited()

    async def test_single_partial_caption_never_opens(self):
        tab = SimpleNamespace(lock=asyncio.Lock(), dialog=None, command=AsyncMock(), enter_text=AsyncMock(),
                              click=AsyncMock(), key=AsyncMock())
        sites = Sites(SimpleNamespace(get_tab=lambda _: tab), SimpleNamespace(data={}))
        sites.probe = AsyncMock(return_value={"base_url": BASE, "login_state": "signed_in"})
        sites.search_text = AsyncMock(return_value=True)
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
        found = {"state": "help_topic_found", "article_revision": "a", "topic_point": {"x": 1, "y": 2},
                 "topic_url": url + "&token=private"}
        sites.read_help_document = AsyncMock(return_value={"state": "section_observed", "url": url, "title": "Topic"})
        with patch("acumatica_proxy.sites.observe", new=AsyncMock(return_value=found)):
            pending = await sites.get_screen_help("t", topic="Topic", wait_ms=0)
            result = await sites.get_screen_help("t", topic="Topic", wait_ms=1000)
        self.assertEqual((pending["state"], result["state"]), ("help_pending", "section_observed"))
        self.assertEqual(pending["url"], url)
        self.assertEqual(result["url"], url)
        tab.click.assert_awaited_once_with(found["topic_point"])


class ValueTests(unittest.TestCase):
    def test_grouped_integer_matches_only_a_comma_grouped_display(self):
        self.assertTrue(equivalent("1,500.00", "1,500", "qp-number-editor"))
        self.assertTrue(equivalent("1,500.00", "1500", "number"))
        self.assertFalse(equivalent("1,500.00", "1,50", "qp-number-editor"))
        self.assertFalse(equivalent("1.500,00", "1,500", "qp-number-editor"))
        self.assertFalse(equivalent("1,500.00", "1,500", "text"))

    def test_masked_date_editor_placeholders_are_not_digits(self):
        # Live QA 067 grid date editor after typing 01/01/2020.
        self.assertTrue(equivalent("_1/_1/2020", "01/01/2020", "qp-datetime-edit"))
        self.assertFalse(equivalent("1_/__/____", "01/01/2020", "qp-datetime-edit"))
        self.assertFalse(equivalent("_1/_1/2020", "01/01/2020", "text"))


class PersistenceCheckTests(unittest.TestCase):
    def test_verifying_reload_has_the_navigation_budget(self):
        # A clean PM301000 reload took 9.3-9.7 s on QA; the check must not end before navigation can arrive.
        self.assertGreaterEqual(modern.PERSISTENCE_CHECK_SECONDS, 22)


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


class ShortReferenceTests(unittest.TestCase):
    def test_reads_accept_a_short_control_reference_and_writes_do_not(self):
        ui = Modern(SimpleNamespace(), SimpleNamespace(data={}))
        ui.key_fields = lambda data: ["Document.RefNbr"]
        tab = SimpleNamespace(id="t", draft=None)
        before = {"screen_id": "AA100000", "context": CONTEXT, "record": {"Document.RefNbr": "X1"},
                  "dialog_ref": None}
        short = {"tab_id": "t", "screen_id": "AA100000", "name": "grid"}
        guard = ui.guard_reference(tab, BASE, before, short)
        self.assertEqual(guard["screen"], "AA100000")
        with self.assertRaises(OperationError):
            ui.guard_reference(tab, BASE, before, {**short, "record_key": {"Document.RefNbr": "X2"}})
        with self.assertRaises(OperationError) as error:
            ui.guard_reference(tab, BASE, before, {**short, "base_url": BASE, "context": CONTEXT}, for_write=True)
        self.assertEqual(error.exception.details["code"], "stale_reference")


class OpenByKeyArgumentTests(unittest.IsolatedAsyncioTestCase):
    async def test_key_is_used_alone_and_names_distinct_existing_fields(self):
        ui = Modern(SimpleNamespace(), SimpleNamespace(data={}))
        for arguments in ({"refresh": True}, {"discard_changes": True, "refresh": True,
                                              "record_ref": {"tab_id": "t"}}):
            with self.assertRaises(OperationError) as error:
                await ui.open_screen("t", "AA100000", key={"Document.RefNbr": "X1"}, **arguments)
            self.assertEqual(error.exception.details["code"], "invalid_arguments")
        for key in ({"Document.RefNbr": "X1", "Other.RefNbr": "X2"}, {"Document.RefNbr": "<NEW>"}):
            with self.assertRaises(OperationError) as error:
                await ui.open_screen("t", "AA100000", key=key)
            self.assertEqual(error.exception.details["code"], "invalid_arguments")

    def test_requested_key_is_a_part_of_the_observed_key(self):
        observed = {"Document.Module": "PM", "Document.RefNbr": "PM0001"}
        self.assertTrue(Modern.key_matches(observed, {"RefNbr": "PM0001"}))
        self.assertTrue(Modern.key_matches(observed, {"Document.RefNbr": "PM0001", "Module": "PM"}))
        self.assertFalse(Modern.key_matches(observed, {"RefNbr": "PM0002"}))
        self.assertFalse(Modern.key_matches(observed, {"Other.RefNbr": "PM0001"}))
        self.assertFalse(Modern.key_matches({}, {"RefNbr": "PM0001"}))

    async def test_recordless_discard_needs_exactly_one_reference(self):
        ui = Modern(SimpleNamespace(), SimpleNamespace(data={}))
        with self.assertRaises(OperationError):
            await ui.open_screen("t", "AA100000", refresh=True, discard_changes=True)
        with self.assertRaises(OperationError):
            await ui.open_screen("t", "AA100000", refresh=True, discard_changes=True, record_ref={"tab_id": "t"},
                                 screen_ref={"tab_id": "t", "screen_id": "AA100000"})
        with self.assertRaises(OperationError):
            await ui.open_screen("t", "AA100000", screen_ref={"tab_id": "t", "screen_id": "AA100000"})


class ActionDestinationTests(unittest.IsolatedAsyncioTestCase):
    async def test_operation_status_names_the_record_a_command_left(self):
        ui = Modern(SimpleNamespace(), SimpleNamespace(data={}))
        context = {"tenant": "T", "company": "C", "branch": "B"}
        origin = {"Document.RefNbr": "PM0001"}
        tab = SimpleNamespace(id="t", network={}, action_navigation={
            "epoch": 1, "screen": "AA100000", "started": __import__("time").perf_counter(), "context": context,
            "key": origin})
        current = {"state": "ready", "screen_id": "AA100000", "context": context, "busy": False,
                   "record": {"Document.RefNbr": "PM0002"}, "key_fields": ["Document.RefNbr"],
                   "ref": {"tab_id": "t"}, "record_ref": {"tab_id": "t", "key": {"Document.RefNbr": "PM0002"}}}
        ui.snapshot = AsyncMock(return_value=current)
        ui.read = AsyncMock(return_value=current)
        found = await ui.action_destination(tab, "http://site/")
        self.assertEqual(found["destination"]["record_ref"]["key"], {"Document.RefNbr": "PM0002"})
        self.assertEqual(found["origin_key"], origin)
        ui.snapshot = ui.read = AsyncMock(return_value={**current, "record": origin})
        self.assertEqual(await ui.action_destination(tab, "http://site/"), {})

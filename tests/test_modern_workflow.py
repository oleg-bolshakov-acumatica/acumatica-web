import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest

from acumatica_contract import OperationError, json_bytes, validate_arguments
from acumatica_proxy.grid import Grid
from acumatica_proxy.modern import Modern
from acumatica_proxy.training import Training
from scripts.project_smoke import create_project


BASE = "http://example.test:30257/Demo/"
CONTEXT = {"tenant": "Demo", "company": "Sandbox", "branch": "HQ"}


class FixtureTab:
    def __init__(self):
        self.id = "fixture-tab"
        self.target_id = "fixture-target"
        self.site = {"tab_id": self.id, "base_url": BASE, "tenant": "Demo", "login_state": "signed_in"}
        self.lock = asyncio.Lock()
        self.input_lock = asyncio.Lock()
        self.browser = self
        self.read_only_targets = set()
        self.observed_dirty = None
        self.draft = None
        self.lookup = None
        self.network = set()
        self.network_epoch = 0
        self.active_filters = {}
        self.dialog = None
        self.mode = "grid"
        self.record = None
        self.stored = {}
        self.in_lookup = False
        self.confirm_template = False
        self.template_confirmation = False
        self.lookup_reads_before_rows = 0
        self.lookup_reads_before_controls = 0
        self.lookup_search = ""
        self.lookup_requires_search = False
        self.dirty = False
        self.save_status = None
        self.navigation_epoch = 0
        self.refresh_reads_before_record = 0
        self.refresh_transient_timeout = False
        self.foreground = True
        self.foreground_changes = 0
        self.section = "SummaryTab"
        self.tab_reads_before_hit = 0
        self.world = None
        self.filter = ""
        self.grid_reads_before_rows = 0
        self.saved_count = 0
        self.duplicate = False
        self.classic = False
        self.drop_after_save = False
        self.keyboard = []
        self.focused_input = None
        self.submit_calls = 0

    async def targets(self):
        return [(self, BASE + "Main?ScreenId=PM301000")]

    async def observe_network(self):
        pass

    async def command(self, method, params=None):
        if method == "Page.reload":
            self.navigation_epoch += 1
            self.record = self.stored[self.record["id"]].copy()
        if method == "Page.bringToFront":
            self.foreground = True
            self.foreground_changes += 1
        return {}

    async def click(self, point, *, count=1):
        event = point["x"]
        self.focused_input = event
        if event == "insert":
            self.mode = "form"
            self.record = {"id": "", "description": "", "template": "", "billing": ""}
            self.dirty = True
        elif event == "lookup":
            self.in_lookup = True
        elif event == "template":
            self.in_lookup = False
            if self.confirm_template:
                self.template_confirmation = True
            else:
                self.record.update(template="STANDARD", billing="On Demand")
        elif event == "proceed":
            self.template_confirmation = False
            self.record.update(template="STANDARD", billing="On Demand")
        elif event == "save":
            if self.record["id"] == "<NEW>":
                self.record["id"] = "PR0001"
            self.stored[self.record["id"]] = self.record.copy()
            self.dirty = False
            self.save_status = "saved"
            self.saved_count += 1
            if self.drop_after_save:
                raise OperationError("chrome_disconnected", "Dropped fixture response.", "unknown")
        elif event == "record":
            self.mode = "form"
            self.record = next(iter(self.stored.values())).copy()
        elif event == "submit":
            self.submit_calls += 1
            self.site["login_state"] = "signed_in"
        elif event == "TasksTab":
            self.section = event

    async def enter_text(self, point, value):
        key = point["x"]
        if key == "filter":
            self.filter = value
        elif key == "lookup_search":
            self.lookup_search = value
        elif key in ("user", "password"):
            self.keyboard.append((key, value))
        else:
            self.record[key] = value
            self.dirty = True

    async def key(self, key, *, modifiers=0):
        pass

    async def replace_text(self, value):
        await self.enter_text({"x": self.focused_input}, value)

    async def login_observation(self, tab, base, task="observe", **options):
        if task == "text_guard_status":
            return {"state": "observed", "delivered": True, "focused": True}
        check = options.get("text_check") or {}
        focused = self.focused_input == task and check.get("editor_ref") == task
        return {"state": "ready", "tenants": [], "needs_tenant": False, "point": {"x": task, "y": 0},
                "editor_ref": task, "focused": focused, "armed": focused and bool(check.get("arm"))}


class FixtureSites:
    def __init__(self, tab):
        self.browsers = SimpleNamespace(get_tab=lambda _: tab)
        self.configured = [BASE]

    async def probe(self, tab, *_args, **_kwargs):
        return tab.site


class FixtureModern(Modern):
    async def read(self, tab, base, want, **options):
        observed = tab.record or {}
        if want == "screen_state" and tab.refresh_transient_timeout:
            tab.refresh_transient_timeout = False
            raise OperationError("chrome_timeout", "Fixture returned a transient CDP timeout.")
        if want == "screen_state" and tab.refresh_reads_before_record:
            tab.refresh_reads_before_record -= 1
            observed = {}
        record = {"Project.ContractCD": observed["id"]} if observed.get("id") else {}
        dialog = "Project Template" if tab.in_lookup else "Confirm template" if tab.template_confirmation else None
        common = {"state": "unsupported_ui" if tab.classic else "ready",
                  "screen_id": "PM301000", "context": dict(CONTEXT), "record": record, "busy": False,
                  "screen_kind": tab.mode,
                  "dialog": dialog, "dialog_id": ("LoadFromTemplateDialog" if tab.template_confirmation else
                                                  "template-picker" if dialog else None),
                  "new_record": observed.get("id") == "<NEW>" or (tab.mode == "form" and tab.dirty and
                  observed.get("id") not in tab.stored and not observed.get("template")),
                  "errors": [], "dirty": tab.dirty, "save_enabled": tab.dirty, "save_status": tab.save_status}
        point = lambda name: {"point": {"x": name, "y": 0}}
        if want == "text_guard_status":
            return {"state": "observed", "delivered": True, "focused": True, "committed": options.get("commit", False)}
        if tab.template_confirmation:
            common["dialog_detail"] = {"message": "Creation of the project based on the selected template may take time.",
                                       "actions": [{"name": "Proceed", "label": "Proceed", "enabled": True}]}
        names = {"ContractCD": "id", "Description": "description", "TemplateID": "template", "BillingType": "billing"}
        grid = {"name": "Results", "view": "Results", "container": "", "label": "", "role": "grid"}
        if want == "snapshot":
            data = [{"name": name, "view": "Project", "container": "Project_form", "label": name,
                     "role": "text", "editor": "text", "editable": name != "BillingType", "max_length": 12,
                     "required": True, "lookup": name == "TemplateID", "value": observed.get(key, "")}
                    for name, key in names.items()] if tab.mode == "form" and not dialog else []
            return {**common, "fields": data, "grids": [grid] if tab.mode == "grid" else [],
                    "actions": [], "screen_kind": tab.mode}
        if want in ("insert", "save"):
            return {**common, **point(want)}
        if want == "command" and tab.template_confirmation:
            return {**common, **point("proceed"), "action": {"name": "Proceed", "scope": "dialog", "aliases": []}}
        if want == "field":
            key = names[options["ref"]["name"]]
            check = options.get("text_check") or {}
            focused = tab.focused_input == key and check.get("editor_ref") == key
            return {**common, **point("lookup" if options["lookup"] else key), "editor": "text", "value": observed[key],
                    "editor_ref": key, "focused": focused, "armed": focused and bool(check.get("arm"))}
        if want == "lookup":
            if tab.lookup_reads_before_rows:
                tab.lookup_reads_before_rows -= 1
                return {**common, "lookup_present": True, "keys": [], "rows_state": "loading"}
            if tab.lookup_reads_before_controls:
                tab.lookup_reads_before_controls -= 1
                return {**common, "lookup_present": True, "keys": ["TRAINING"], "rows_state": "rendered"}
            keys = ["TRAINING"] if tab.lookup_requires_search and not tab.lookup_search else ["TRAINING", "STANDARD"]
            if tab.lookup_search:
                keys = [key for key in keys if key == tab.lookup_search]
            count = (2 if tab.duplicate else 1) if options.get("key") in keys else 0
            check = options.get("text_check") or {}
            focused = tab.focused_input == "lookup_search" and check.get("editor_ref") == "lookup_search"
            return {**common, **point("template"), "lookup_present": True, "keys": keys, "matches": count,
                    "rows_state": "rendered" if keys else "empty", "search_value": tab.lookup_search,
                    "search_point": point("lookup_search")["point"],
                    "search_target": {**point("lookup_search"), "editor_ref": "lookup_search", "focused": focused,
                                      "armed": focused and bool(check.get("arm"))}}
        if want == "screen_tab":
            name = options["name"]
            selected = name == tab.section
            if tab.tab_reads_before_hit:
                tab.tab_reads_before_hit -= 1
                return {**common, "foreground": tab.foreground, "candidates": [{"name": name}]}
            return {**common, "foreground": tab.foreground, "selected": selected,
                    "screen_tab": {"name": name, "active": selected},
                    **point(name if tab.foreground else "covered")}
        if want == "grid_quick":
            check = options.get("text_check") or {}
            focused = tab.focused_input == "filter" and check.get("editor_ref") == "filter"
            return {**common, **point("filter"), "editor_ref": "filter", "quick_filter": tab.filter,
                    "focused": focused, "armed": focused and bool(check.get("arm"))}
        if want in ("grid_record", "grid_read"):
            rows = [{"values": {"Project__ContractCD": item["id"], "Description": item["description"]},
                     "index": None, "rendered_key": item["id"]} for item in tab.stored.values()
                    if not tab.filter or tab.filter in item["id"]]
            columns = [{"name": name, "caption": name, "filtered": False, "filter_value": None}
                       for name in ("Project__ContractCD", "Description")]
            if want == "grid_read" and tab.grid_reads_before_rows:
                tab.grid_reads_before_rows -= 1
                return {**common, "busy": True, "columns": columns, "rows": []}
            return {**common, **point("record"), "rows": rows, "columns": columns, "total": len(rows),
                    "virtual": False, "paged": False, "scroll": None, "remaining_rendered": False,
                    "empty": not rows, "quick_filter": tab.filter, "matches": len(rows)}
        return common


def control(snapshot, item):
    """A control reference is the result's shared reference plus the control's identity."""
    return {**snapshot["ref"], "name": item["name"], "view": item["view"], "container": item["container"]}


class ModernWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.runner = asyncio.Runner()
        self.addCleanup(self.runner.close)
        self.tab = FixtureTab()
        self.ui = FixtureModern(FixtureSites(self.tab), SimpleNamespace(
            data={"record_keys": {"PM301000": ["Project.ContractCD"]}}))
        self.grids = Grid(self.ui)
        self.operations = {"get_site_info": self.get_site_info}
        self.operations.update({name: getattr(self.ui, name) for name in (
            "open_screen", "inspect_screen", "new_record", "set_field", "open_lookup", "select_lookup",
            "select_tab", "save_record", "invoke_action", "wait_for")})
        self.operations.update({name: getattr(self.grids, name) for name in ("read_grid", "filter_grid", "open_record")})

    async def get_site_info(self, tab_id, refresh):
        return self.tab.site

    def tool(self, name, **args):
        return self.runner.run(self.operations[name](**validate_arguments(name, args)))

    def test_project_smoke_replies_to_the_expected_template_confirmation(self):
        self.tab.confirm_template = True
        result = create_project(self, SimpleNamespace(base_url=BASE, tenant="Demo", tab_id=self.tab.id,
                                                     profile=None, project_id="MCP0002", customer=None,
                                                     template="STANDARD", description="Confirmed fixture"))
        self.assertEqual(result["state"], "verified")
        self.assertEqual(self.tab.stored["MCP0002"]["template"], "STANDARD")

    def test_create_and_verify_project_from_template_through_public_contract(self):
        result = create_project(self, SimpleNamespace(base_url=BASE, tenant="Demo", tab_id=self.tab.id,
                                                     profile=None, project_id="MCP0001", customer=None,
                                                     template=None, description="Fixture project from template"))
        self.assertEqual(result["state"], "verified")
        self.assertEqual(result["template"], "STANDARD")
        self.assertEqual(result["record"]["key"], {"Project.ContractCD": "MCP0001"})
        self.assertEqual(self.tab.stored["MCP0001"]["billing"], "On Demand")
        self.assertEqual(self.tab.saved_count, 1)

    def test_stale_record_reference_prevents_saving_the_next_record(self):
        self.tab.mode = "form"
        self.tab.record = {"id": "OLD", "description": "", "template": "", "billing": ""}
        self.tab.dirty = True
        old = self.tool("inspect_screen", tab_id=self.tab.id)
        self.tab.record["id"] = "OTHER"
        with self.assertRaises(OperationError) as error:
            self.tool("save_record", tab_id=self.tab.id, record_ref=old["record_ref"])
        self.assertEqual(error.exception.details["code"], "record_context_changed")
        self.assertEqual(self.tab.saved_count, 0)

    def test_lookup_rejects_duplicate_exact_key(self):
        self.tool("new_record", tab_id=self.tab.id)
        new = self.tool("inspect_screen", tab_id=self.tab.id)
        template = next(item for item in new["fields"] if item["name"] == "TemplateID")
        self.tab.duplicate = True
        with self.assertRaises(OperationError) as error:
            self.tool("select_lookup", tab_id=self.tab.id, field_ref=control(new, template), key="STANDARD")
        self.assertEqual(error.exception.details["code"], "ambiguous_lookup_key")
        self.assertEqual(self.tab.record["template"], "")

    def test_waits_for_cold_lookup_rows_before_searching(self):
        self.tool("new_record", tab_id=self.tab.id)
        new = self.tool("inspect_screen", tab_id=self.tab.id)
        template = next(item for item in new["fields"] if item["name"] == "TemplateID")
        self.tab.lookup_reads_before_rows = 3
        result = self.tool("select_lookup", tab_id=self.tab.id, field_ref=control(new, template), key="STANDARD")
        self.assertEqual(result["state"], "updated")
        self.assertEqual(self.tab.lookup_search, "")

    def test_waits_for_exact_lookup_row_when_the_search_box_is_not_yet_hit_testable(self):
        self.tool("new_record", tab_id=self.tab.id)
        new = self.tool("inspect_screen", tab_id=self.tab.id)
        template = next(item for item in new["fields"] if item["name"] == "TemplateID")
        self.tab.lookup_reads_before_controls = 3
        result = self.tool("select_lookup", tab_id=self.tab.id, field_ref=control(new, template), key="STANDARD")
        self.assertEqual(result["state"], "updated")
        self.assertEqual(self.tab.lookup_search, "")

    def test_searches_in_the_open_selector_for_an_unrendered_key(self):
        self.tool("new_record", tab_id=self.tab.id)
        new = self.tool("inspect_screen", tab_id=self.tab.id)
        template = next(item for item in new["fields"] if item["name"] == "TemplateID")
        self.tab.lookup_requires_search = True
        result = self.tool("select_lookup", tab_id=self.tab.id, field_ref=control(new, template), key="STANDARD")
        self.assertEqual(result["state"], "updated")
        self.assertEqual(self.tab.lookup_search, "STANDARD")

    def test_selector_reports_a_completed_empty_search(self):
        self.tool("new_record", tab_id=self.tab.id)
        new = self.tool("inspect_screen", tab_id=self.tab.id)
        template = next(item for item in new["fields"] if item["name"] == "TemplateID")
        with self.assertRaises(OperationError) as error:
            self.tool("select_lookup", tab_id=self.tab.id, field_ref=control(new, template), key="MISSING")
        self.assertEqual(error.exception.details["code"], "lookup_key_not_found")
        self.assertTrue(self.tab.in_lookup)
        self.assertEqual(self.tab.record["template"], "")

    def test_verifies_auto_numbered_save_and_waits_for_same_key_after_reload(self):
        self.tab.mode = "form"
        self.tab.record = {"id": "<NEW>", "description": "Fixture", "template": "STANDARD", "billing": "On Demand"}
        self.tab.dirty = True
        draft = self.tool("inspect_screen", tab_id=self.tab.id)
        self.assertNotIn("draft_id", draft["record_ref"])
        self.tab.network.add("unrelated-fixture-post")
        saved = self.tool("save_record", tab_id=self.tab.id, record_ref=draft["record_ref"])
        self.assertEqual(saved["state"], "saved")
        self.assertEqual(saved["record_ref"]["key"], {"Project.ContractCD": "PR0001"})
        self.assertEqual(self.tab.saved_count, 1)
        self.tab.network.clear()

        self.tab.refresh_reads_before_record = 2
        self.tab.refresh_transient_timeout = True
        reopened = self.tool("open_screen", tab_id=self.tab.id, screen_id="PM301000", refresh=True)
        self.assertEqual(self.tab.refresh_reads_before_record, 0)
        self.assertEqual(reopened["record_ref"], saved["record_ref"])

    def test_tab_selection_refocuses_and_resolves_the_target(self):
        self.tab.foreground = False
        self.tab.tab_reads_before_hit = 2
        result = self.tool("select_tab", tab_id=self.tab.id, screen_id="PM301000", tab_name="TasksTab")
        self.assertEqual(result["state"], "selected")
        self.assertEqual(self.tab.foreground_changes, 1)
        self.assertEqual(self.tab.section, "TasksTab")

    def test_link_from_project_invoices_correlates_ar_document_key(self):
        invoice = {"state": "ready", "screen_id": "AR301000",
                   "record": {"Document.DocType": "Invoice", "Document.RefNbr": "AR101010"}}
        aliases = {"ARRefNbr": "Document.RefNbr"}
        self.assertEqual(Grid.record_result(invoice, {"ARRefNbr": "AR101010", "DocType": "Invoice"}, aliases)["state"],
                         "opened")
        self.assertEqual(Grid.record_result(invoice, {"ARRefNbr": "AR101010"}, aliases)["state"],
                         "record_context_unverified")
        self.assertEqual(Grid.record_result(invoice, {"ARRefNbr": "AR101011", "DocType": "Invoice"}, aliases)["state"],
                         "record_context_unverified")
        requested = {"ARRefNbr": "AR101010"}
        route = [["RefNbr", "AR101010"], ["DocType", "Invoice"]]
        self.assertEqual(Grid.record_result(invoice, requested, {"ARRefNbr": "RefNbr"}, route_keys=route)["state"],
                         "opened")
        self.assertEqual(Grid.record_result(invoice, requested, aliases,
                                           route_keys=[["Unrelated", "Invoice"]])["state"],
                         "record_context_unverified")
        self.assertEqual(Grid.record_result(invoice, requested, aliases,
                                           route_keys=[*route, ["Document.DocType", "DebitAdj"]])["state"],
                         "record_context_unverified")
        self.assertEqual(Grid.record_result(invoice, requested, aliases, {"tenant": "Other"}, route_keys=route)["state"],
                         "record_context_unverified")

    def test_reconciles_save_after_an_interrupted_reply_without_repeating(self):
        self.tab.mode = "form"
        self.tab.record = {"id": "UNSAVED", "description": "Fixture", "template": "STANDARD", "billing": "On Demand"}
        self.tab.dirty = True
        self.tab.drop_after_save = True
        old = self.tool("inspect_screen", tab_id=self.tab.id)
        result = self.tool("save_record", tab_id=self.tab.id, record_ref=old["record_ref"])
        self.assertEqual(result["state"], "saved")
        self.assertEqual(self.tab.saved_count, 1)

    def test_grid_can_report_empty_results_and_open_a_business_key(self):
        self.tab.stored["ONE"] = {"id": "ONE", "description": "Sample", "template": "STANDARD", "billing": "On Demand"}
        snapshot = self.tool("inspect_screen", tab_id=self.tab.id)
        ref = control(snapshot, snapshot["grids"][0])
        result = self.tool("filter_grid", tab_id=self.tab.id, grid_ref=ref,
                           filter={"operator": "contains", "value": "missing"})
        self.assertTrue(result["empty"])
        self.assertEqual(result["state"], "filtered")
        self.tool("filter_grid", tab_id=self.tab.id, grid_ref=ref, filter={"operator": "contains", "value": "ONE"})
        rows = self.tool("read_grid", tab_id=self.tab.id, grid_ref=ref, limit=1)
        self.assertEqual(rows["coverage"], "requested_range")
        opened = self.tool("open_record", tab_id=self.tab.id, grid_ref=ref, key={"Project__ContractCD": "ONE"})
        self.assertEqual(opened["state"], "opened")

    def test_waits_for_the_cold_grid_before_reporting_coverage(self):
        self.tab.stored["ONE"] = {"id": "ONE", "description": "Sample", "template": "", "billing": ""}
        self.tab.grid_reads_before_rows = 2
        snapshot = self.tool("inspect_screen", tab_id=self.tab.id)
        rows = self.tool("read_grid", tab_id=self.tab.id, grid_ref=control(snapshot, snapshot["grids"][0]), limit=1)
        self.assertEqual(rows["coverage"], "requested_range")
        self.assertEqual(rows["rows"][0]["rendered_key"], "ONE")

    def test_classic_screen_exposes_no_actions(self):
        self.tab.classic = True
        with self.assertRaises(OperationError) as error:
            self.tool("new_record", tab_id=self.tab.id)
        self.assertEqual(error.exception.details["code"], "unsupported_ui")


class LoginGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_site_without_tenant_selector_allows_bound_training_login(self):
        tab = FixtureTab()
        tab.site.update(login_state="login_required", tenant=None)

        config = SimpleNamespace(data={"training_profiles": {"admin": {
            "base_url": BASE, "username": "admin", "password_file": "fixture",
        }}}, local_path=Path)
        training = Training(FixtureSites(tab), config)
        training.observe = tab.login_observation
        training.password = lambda _: "synthetic-password"
        result = await training.sign_in_demo(tab.id)
        self.assertEqual(result["state"], "signed_in")
        self.assertEqual(tab.keyboard, [("user", "admin"), ("password", "synthetic-password")])
        self.assertEqual(tab.submit_calls, 1)

    async def test_unverified_tenant_does_not_read_password_or_enter_credentials(self):
        tab = FixtureTab()
        tab.site["login_state"] = "login_required"

        async def evaluate(_):
            return {"state": "ready", "tenants": ["Other"]}

        tab.evaluate = evaluate
        config = SimpleNamespace(data={"training_profiles": {"admin": {
            "base_url": BASE, "tenant": "Demo", "username": "admin", "password_file": "absent",
        }}}, local_path=Path)
        training = Training(FixtureSites(tab), config)
        result = await training.sign_in_demo(tab.id)
        self.assertEqual(result["state"], "training_tenant_mismatch")
        self.assertEqual(tab.keyboard, [])
        self.assertEqual(tab.submit_calls, 0)


class InlineCredentialTests(unittest.IsolatedAsyncioTestCase):
    def training(self, **data):
        tab = FixtureTab()
        tab.site.update(login_state="login_required", tenant=None)

        config = SimpleNamespace(data=data, local_path=Path)
        training = Training(FixtureSites(tab), config)
        training.observe = tab.login_observation
        return tab, training

    async def test_call_level_login_works_without_a_profile_and_is_not_returned(self):
        tab, training = self.training()
        result = await training.sign_in_demo(tab.id, username="admin", password="from-the-request",
                                             expected_base_url=BASE)
        self.assertEqual(result["state"], "signed_in")
        self.assertEqual(tab.keyboard, [("user", "admin"), ("password", "from-the-request")])
        self.assertNotIn("from-the-request", json_bytes(result).decode())

    async def test_call_level_login_rejects_another_virtual_directory_before_input(self):
        tab, training = self.training()
        with self.assertRaises(OperationError) as error:
            await training.sign_in_demo(tab.id, username="admin", password="fixture",
                                        expected_base_url="http://example.test:30257/Another/")
        self.assertEqual(error.exception.details["code"], "training_site_mismatch")
        self.assertEqual(tab.keyboard, [])

    async def test_call_level_login_returns_tenants_before_entering_credentials(self):
        tab, training = self.training()

        async def observe(*_args, **_options):
            return {"state": "ready", "needs_tenant": True, "choices": [
                {"name": "Demo East", "key": "1"}, {"name": "Demo West", "key": "2"},
            ]}

        training.observe = observe
        result = await training.sign_in_demo(tab.id, username="fixture-user", password="fixture-secret",
                                             expected_base_url=BASE)
        self.assertEqual(result["state"], "training_tenant_required")
        self.assertEqual(result["tenant_choices"], ["Demo East", "Demo West"])
        self.assertEqual(tab.keyboard, [])
        self.assertEqual(tab.submit_calls, 0)
        self.assertNotIn("fixture-secret", json_bytes(result).decode())

    async def test_operator_can_disable_call_level_login(self):
        tab, training = self.training(inline_credentials=False)
        with self.assertRaises(OperationError) as error:
            await training.sign_in_demo(tab.id, username="admin", password="x")
        self.assertEqual(error.exception.details["code"], "inline_credentials_disabled")
        self.assertEqual(tab.keyboard, [])

    async def test_login_needs_both_values_and_no_profile(self):
        tab, training = self.training()
        for arguments in ({"username": "admin"}, {"password": "x"}, {"username": "a", "password": "b", "profile": "p"}):
            with self.assertRaises(OperationError) as error:
                await training.sign_in_demo(tab.id, **arguments)
            self.assertEqual(error.exception.details["code"], "invalid_arguments")
        self.assertEqual(tab.keyboard, [])

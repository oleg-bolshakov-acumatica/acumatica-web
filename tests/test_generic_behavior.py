import asyncio
from types import SimpleNamespace
import unittest

from acumatica_contract import OperationError, validate_arguments
from acumatica_proxy.grid import Grid
from acumatica_proxy.modern import Modern, changed_fields, compact


def make_modern(**settings):
    return Modern(SimpleNamespace(), SimpleNamespace(data=settings))


class ActionPolicyTests(unittest.TestCase):
    def test_restricted_commands_are_refused_before_any_browser_access(self):
        ui = make_modern(action_policy={"profile": "edit"})
        for command in ("Release", "release all", "Process", "Delete", "ProcessAll"):
            with self.assertRaises(OperationError) as error:
                asyncio.run(ui.invoke_action("tab", "XX000000", command))
            self.assertEqual(error.exception.details["code"], "action_restricted")

    def test_operator_can_allow_a_restricted_command_and_deny_another(self):
        ui = make_modern(action_policy={"profile": "edit", "allow": ["Release"], "deny": ["Activate"]})
        ui.check_command("t", "Release")
        ui.check_command("t", "Save As Draft")
        with self.assertRaises(OperationError):
            ui.check_command("t", "activate")

    def test_policy_settings_are_validated(self):
        with self.assertRaises(ValueError):
            make_modern(action_policy={"allow": "Release"})

    def test_ordinary_screen_commands_need_no_screen_specific_entry(self):
        make_modern().check_command("t", "Recalculate Totals")


class ReferenceTests(unittest.TestCase):
    def test_short_reference_is_accepted_and_normalized(self):
        args = validate_arguments("set_field", {"tab_id": "t", "value": "x",
                                                "field_ref": {"tab_id": "t", "screen_id": "AB123456", "name": "Qty"}})
        self.assertEqual(args["field_ref"]["view"], "")
        self.assertNotIn("base_url", args["field_ref"])
        # The backend validates the normalized arguments again. That must succeed.
        self.assertEqual(validate_arguments("set_field", args), args)

    def test_reference_without_name_or_label_is_rejected(self):
        with self.assertRaises(OperationError) as error:
            validate_arguments("open_lookup", {"tab_id": "t", "field_ref": {"tab_id": "t", "screen_id": "AB123456"}})
        self.assertEqual(error.exception.details["code"], "invalid_arguments")

    def test_action_accepts_dialog_scope_and_expectation(self):
        args = validate_arguments("invoke_action", {"tab_id": "t", "screen_id": "AB123456", "command": "OK",
                                                    "scope": "dialog", "expect": {"field": "Status", "value": "Open"}})
        self.assertEqual(args["scope"], "dialog")


class ResultShapeTests(unittest.TestCase):
    def test_changed_fields_are_compact(self):
        field = {"name": "A", "view": "V", "container": "c", "label": "A", "role": "text", "ref": {"big": "x" * 300}}
        change = changed_fields({"fields": [{**field, "value": "1"}]}, {"fields": [{**field, "value": "2"}]})
        self.assertEqual(change, [{"name": "A", "view": "V", "container": "c", "label": "A",
                                   "previous": "1", "value": "2"}])

    def test_compact_screen_omits_fields_grids_and_actions(self):
        summary = compact({"state": "ready", "fields": [1], "grids": [2], "actions": [3], "record_ref": None})
        self.assertEqual(summary, {"state": "ready", "record_ref": None})

    def test_record_key_comparison_requires_an_explicit_alias_for_a_different_name(self):
        screen = {"state": "ready", "record": {"Document.XRefNbr": "7"}}
        opened = Grid.record_result(screen, {"RefNbr": "7"}, {"RefNbr": "Document.XRefNbr"})
        self.assertEqual(opened["state"], "opened")
        other = Grid.record_result(screen, {"RefNbr": "7"})
        self.assertEqual(other["state"], "record_context_unverified")


class StubModern(Modern):
    def __init__(self, snapshots):
        super().__init__(SimpleNamespace(), SimpleNamespace(data={}))
        self.snapshots = list(snapshots)

    async def snapshot(self, tab, base, target=None):
        return self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]


class DialogAfterEditTests(unittest.TestCase):
    FIELD = {"name": "A", "view": "V", "container": "c", "label": "A", "role": "text", "ref": {}}

    def screen(self, value, dialog=None):
        return {"state": "ready", "screen_id": "AB123456", "context": {}, "record_ref": None, "errors": [],
                "busy": False, "dialog": dialog, "dialog_id": "d1" if dialog else None,
                "dialog_detail": {"message": "Continue?", "actions": []} if dialog else None,
                "fields": [{**self.FIELD, "value": value}]}

    def test_dialog_opened_by_an_edit_is_reported_for_the_caller_to_answer(self):
        ui = StubModern([self.screen("x", "Confirm")])
        tab = SimpleNamespace(network=False, observed_dirty=None, draft=None, id="t")
        ref = {"name": "A", "view": "", "container": "", "label": "", "role": ""}
        result = asyncio.run(ui.finish_edit(tab, "http://x/", self.screen(""), ref, "x"))
        self.assertEqual(result["state"], "dialog_open")
        self.assertEqual(result["screen"]["dialog_detail"]["message"], "Continue?")
        self.assertNotIn("fields", result["screen"])

    def test_selector_dialog_closing_is_not_reported_as_a_new_dialog(self):
        ui = StubModern([self.screen("x", "Select"), self.screen("x")])
        tab = SimpleNamespace(network=False, observed_dirty=None, draft=None, id="t")
        ref = {"name": "A", "view": "", "container": "", "label": "", "role": ""}
        result = asyncio.run(ui.finish_edit(tab, "http://x/", self.screen(""), ref, "x", ignore_dialog=("Select", "d1")))
        self.assertEqual(result["state"], "updated")



class DefaultPolicyTests(unittest.TestCase):
    def test_default_allows_every_command_and_deny_still_applies(self):
        ui = make_modern()
        for command in ("Release", "Delete", "Void", "Process All"):
            ui.check_command("t", command)
        with self.assertRaises(OperationError):
            make_modern(action_policy={"deny": ["Delete"]}).check_command("t", "Delete")


if __name__ == "__main__":
    unittest.main()

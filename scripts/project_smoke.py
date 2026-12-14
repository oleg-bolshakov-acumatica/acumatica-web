import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import sys

from acumatica_contract import OperationError
from acumatica_contract.config import Config
from acumatica_proxy.sites import Sites

from .mcp_session import StdioSession


QA = "http://bel-hyp-qa-065.int.adds.acumatica.com:30257/"
SCREEN = "PM301000"


def must(result, *states):
    if result.get("state") not in states:
        state = result.get("state", "unknown")
        raise OperationError(state, f"Project walkthrough stopped at state {state}. Inspect the tab in Chrome.",
                             result.get("outcome", "unknown"))
    return result


def control(screen, item):
    """A control reference is the result's shared reference plus the control's identity."""
    return {**screen["ref"], "name": item["name"], "view": item["view"], "container": item["container"]}


def field(screen, name):
    matches = [item for item in screen.get("fields", []) if item["name"].casefold() == name.casefold()
               and item["view"].casefold() in ("project", "")]
    if len(matches) != 1 or not screen.get("ref"):
        raise OperationError("project_field_unavailable", f"Inspect the active Project form for {name}.")
    return {**matches[0], "ref": control(screen, matches[0])}


def choose_key(session, tab, target, preferred=None):
    reference = target["ref"]
    opened = must(session.tool("open_lookup", tab_id=tab, field_ref=reference), "lookup_open")
    if preferred:
        return preferred
    counts = {key: opened["keys"].count(key) for key in set(opened["keys"])}
    choices = sorted(key for key, count in counts.items() if count == 1)
    if not choices:
        raise OperationError("project_lookup_empty", "The lookup did not expose a unique rendered key.")
    return choices[0]


def inspect(session, tab):
    return must(session.tool("inspect_screen", tab_id=tab), "ready")


def matching_record(left, right):
    return bool(left and right and all(left.get(key) == right.get(key) for key in
                                      ("base_url", "screen_id", "tenant", "company", "branch", "key")))


def find_tab(session, args, expected_base):
    if args.tab_id:
        return args.tab_id
    inventory = session.tool("list_sites")
    at_site = [site for site in inventory["sites"] if site["base_url"] == expected_base]
    compatible = [site for site in at_site if args.tenant is None or site["tenant"] == args.tenant]
    if len(compatible) == 1:
        return compatible[0]["tab_id"]
    if not compatible and len(at_site) == 1:
        return at_site[0]["tab_id"]
    if at_site:
        raise OperationError("project_tab_ambiguous", "Supply the tab ID of the intended test session.")
    opened = session.tool("open_site", url=expected_base)
    if opened.get("base_url") != expected_base:
        raise OperationError("project_site_unconfirmed", "Wait for the target site to load in Chrome.")
    return opened["tab_id"]


def create_project(session, args):
    base = Sites._configured([args.base_url])[0]
    tab = find_tab(session, args, base)
    site = session.tool("get_site_info", tab_id=tab)
    if site["base_url"] != base:
        raise OperationError("project_site_mismatch", "The selected tab belongs to a different site.")
    if site["login_state"] != "signed_in" and args.profile:
        must(session.tool("sign_in_demo", tab_id=tab, profile=args.profile), "signed_in", "already_signed_in")
    screen = must(session.tool("open_screen", tab_id=tab, screen_id=SCREEN), "ready")
    if args.tenant is not None and screen["context"].get("tenant") != args.tenant:
        raise OperationError("project_tenant_mismatch", "The Modern UI must display the selected test tenant.")
    tab = must(session.tool("new_record", tab_id=tab), "new_record")["tab_id"]
    new = inspect(session, tab)
    project_code = field(new, "ContractCD")
    if project_code["editable"] and (args.project_id or project_code["value"] in ("", None)):
        project_id = args.project_id or ("MCP" + secrets.token_hex(4).upper())[:project_code["max_length"]]
        must(session.tool("set_field", tab_id=tab, field_ref=project_code["ref"], value=project_id),
             "updated", "unchanged")
    current = inspect(session, tab)
    customer_fields = [item for item in current["fields"] if item["name"].casefold() == "customerid"]
    if args.customer or any(item["required"] and not item["value"] for item in customer_fields):
        customer = field(current, "CustomerID")
        selected = choose_key(session, tab, customer, args.customer)
        must(session.tool("select_lookup", tab_id=tab, field_ref=customer["ref"], key=selected), "updated", "unchanged")
        current = inspect(session, tab)
    template = field(current, "TemplateID")
    template_id = choose_key(session, tab, template, args.template)
    selected = must(session.tool("select_lookup", tab_id=tab, field_ref=template["ref"], key=template_id),
                    "updated", "unchanged", "dialog_open")
    if selected["state"] == "dialog_open":
        dialog = selected["screen"].get("dialog_detail") or {}
        expected = ((selected["screen"].get("dialog_id") or "").casefold().endswith("loadfromtemplatedialog") or
                    "creation of the project based on the selected template" in dialog.get("message", "").casefold())
        replies = [button for button in dialog.get("actions", []) if button.get("enabled") and
                   button.get("label", "").casefold() == "proceed"]
        if not expected or len(replies) != 1:
            raise OperationError("project_template_confirmation_unverified", "Inspect the unexpected template dialog.")
        outcome = session.tool("invoke_action", tab_id=tab, screen_id=selected["screen"]["screen_id"], scope="dialog",
                               command=replies[0]["label"], screen_ref=selected["screen"]["ref"],
                               **({"record_ref": selected["screen"]["record_ref"]} if selected["screen"].get("record_ref") else {}))
        must(outcome, "observed_transition", "action_dispatched", "action_unconfirmed")
        must(session.tool("wait_for", tab_id=tab, condition={"kind": "dialog_closed"}), "met")
    current = inspect(session, tab)
    if field(current, "TemplateID")["value"] != template_id:
        raise OperationError("project_template_unverified", "Read the applied template before editing or saving the draft.")
    description = field(current, "Description")
    marker = args.description or "MCP template test " + datetime.now(timezone.utc).isoformat(timespec="seconds")
    must(session.tool("set_field", tab_id=tab, field_ref=description["ref"], value=marker), "updated", "unchanged")
    current = inspect(session, tab)
    if current["record_ref"] is None:
        raise OperationError("project_record_unverified", "The project key or established draft must be visible before Save.")
    saved = must(session.tool("save_record", tab_id=tab, record_ref=current["record_ref"]), "saved")
    record = saved["record_ref"]
    if record is None:
        raise OperationError("project_key_unverified", "Read the generated project key in Chrome before another save.",
                             "unknown")
    print(json.dumps({"state": "save_observed", "record": record, "template": template_id}), flush=True)
    returned = must(session.tool("open_screen", tab_id=tab, screen_id=SCREEN, refresh=True, detail="full"), "ready")
    if not matching_record(returned["record_ref"], record) and returned.get("screen_kind") == "grid":
        project_id = next(iter(record["key"].values()))
        grids = [item for item in returned["grids"] if item["name"] in ("Results", "grid", "gridResults")]
        if not grids and len(returned["grids"]) == 1:
            grids = returned["grids"]
        if len(grids) == 1:
            grid = control(returned, grids[0])
            must(session.tool("filter_grid", tab_id=tab, grid_ref=grid,
                              filter={"operator": "contains", "value": project_id}), "filtered")
            rows = session.tool("read_grid", tab_id=tab, grid_ref=grid, limit=25)
            id_columns = [column for column in rows["columns"]
                          if column.replace("__", ".").rsplit(".", 1)[-1].casefold() == "contractcd"]
            if len(id_columns) == 1:
                returned = session.tool("open_record", tab_id=tab, grid_ref=grid, key={id_columns[0]: project_id})
    if (not matching_record(returned.get("record_ref"), record) or field(returned, "Description")["value"] != marker or
            field(returned, "TemplateID")["value"] != template_id):
        raise OperationError("project_persistence_unverified", "The saved project could not be matched after refresh.",
                             "unknown")
    return {"state": "verified", "record": record, "template": template_id, "description": marker}


def main():
    parser = argparse.ArgumentParser(description="Create a test project from an observed template and verify it after refresh.")
    parser.add_argument("--config", type=Path, default=Path(".local/config.json"))
    parser.add_argument("--base-url", default=QA)
    parser.add_argument("--tenant", help="Expected tenant when the site requires one.")
    parser.add_argument("--tab-id")
    parser.add_argument("--profile", help="Optional locally configured training profile for sign-in.")
    parser.add_argument("--template", help="Optional key. The default is a unique observed template.")
    parser.add_argument("--project-id", help="Optional ID matching the tenant's configured project dimension.")
    parser.add_argument("--customer", help="Optional existing customer key.")
    parser.add_argument("--description")
    args = parser.parse_args()
    with StdioSession(args.config, Config(args.config).timeout + 6) as session:
        print(json.dumps(create_project(session, args)))


if __name__ == "__main__":
    try:
        main()
    except (OperationError, ValueError, OSError) as error:
        print(f"Project smoke failed: {error}", file=sys.stderr)
        sys.exit(1)

"""Live replay of the 0.6.8 defect fixes on a demo site through a fresh MCP facade.

Run from the repository root while the backend is running:

    python -m scripts.live_replay --config .local/config.json --base-url http://host:port/ [--write]

Each check prints one JSON line with its result and elapsed time. Checks that save data run only with --write.
The screens and demo data below belong to this acceptance example, not to the toolkit.
"""
import argparse
import json
from pathlib import Path
import sys
from time import perf_counter

from acumatica_contract import OperationError

from .mcp_session import StdioSession


TRANSACTIONS = "PM304000"
RATES = "CM301000"
LINE = {"ProjectID": "CSTRREST", "TaskID": "01", "AccountGroupID": "MATERIAL", "Date": "01/01/2020",
        "Description": "Replay line note", "TranCuryAmount": "10"}


class CheckFailed(Exception):
    pass


def expect(condition, message, **evidence):
    if not condition:
        raise CheckFailed(json.dumps({"message": message, **evidence}, ensure_ascii=False)[:1500])


class Replay:
    def __init__(self, session, base_url, write):
        self.session, self.base, self.write = session, base_url, write
        self.tab = None
        self.results = []

    def call(self, name, **arguments):
        return self.session.tool(name, tab_id=self.tab, **arguments) if self.tab else self.session.tool(name, **arguments)

    def check(self, name, function):
        started = perf_counter()
        try:
            detail = function() or {}
            outcome = {"check": name, "result": "pass", **detail}
        except CheckFailed as error:
            outcome = {"check": name, "result": "fail", "detail": str(error)}
        except OperationError as error:
            outcome = {"check": name, "result": "fail", "error": error.details}
        outcome["elapsed_s"] = round(perf_counter() - started, 1)
        self.results.append(outcome)
        print(json.dumps(outcome, ensure_ascii=False), flush=True)

    # Shared steps

    def connect(self):
        sites = self.session.tool("list_sites")
        states = [browser["state"] for browser in sites["chrome"]]
        tabs = [site for site in sites["sites"] if site["base_url"] == self.base]
        if tabs:
            self.tab = tabs[0]["tab_id"]
        else:
            self.tab = self.session.tool("open_site", url=self.base + "Main?ScreenId=" + TRANSACTIONS)["tab_id"]
        expect(all(state in ("connected", "not_running", "debugging_unavailable") for state in states),
               "Chrome reported a failing connection state.", states=states)
        return {"chrome": states, "tab_id": self.tab}

    def screen(self, screen_id, **arguments):
        result = self.call("open_screen", screen_id=screen_id, **arguments)
        expect(result["state"] == "ready", f"{screen_id} did not open.", state=result["state"])
        return result

    def fresh_draft(self):
        screen = self.screen(TRANSACTIONS)
        if screen.get("dirty"):
            screen = self.screen(TRANSACTIONS, refresh=True, discard_changes=True, record_ref=screen["record_ref"])
        draft = self.call("new_record")
        expect(draft["state"] in ("new_record", "ready"), "new_record failed.", state=draft["state"])
        return draft

    @staticmethod
    def grid_ref(screen, name):
        return {**screen["ref"], "name": name}

    # Checks

    def dirty_and_discard(self):
        draft = self.fresh_draft()
        expect(draft.get("dirty") is False, "A clean draft must report dirty=false.", dirty=draft.get("dirty"))
        edited = self.call("set_field", field_ref={**draft["ref"], "name": "Description"}, value="Replay dirty")
        expect(edited["state"] == "updated" and edited["screen"]["dirty"] is True, "An edit must report dirty=true.",
               state=edited["state"], dirty=edited.get("screen", {}).get("dirty"))
        leaving = self.call("open_screen", screen_id=RATES)
        expect(leaving["state"] == "unsaved_changes", "Leaving a dirty form must stop at unsaved_changes.",
               state=leaving["state"])
        started = perf_counter()
        discarded = self.screen(TRANSACTIONS, refresh=True, discard_changes=True, record_ref=leaving["record_ref"])
        elapsed = perf_counter() - started
        expect(discarded.get("discarded_changes") and discarded.get("dirty") is False, "Discard did not leave a clean form.")
        expect(elapsed < 7, "Discard took too long.", seconds=round(elapsed, 1))
        return {"discard_s": round(elapsed, 1)}

    def grid_document(self):
        draft = self.fresh_draft()
        self.call("set_field", field_ref={**draft["ref"], "name": "Description"}, value="Replay document")
        inserted = self.call("invoke_action", screen_id=TRANSACTIONS, command="insert", scope="grid", container="grid",
                             record_ref=draft["record_ref"])
        expect(inserted.get("new_row_index") is not None, "Grid insert did not add a row.", state=inserted["state"])
        grid = self.grid_ref(draft, "grid")
        rows = self.call("read_grid", grid_ref=grid, limit=5)["rows"]
        expect(len(rows) == 1, "Expected one new row.", rows=len(rows))
        row_id = rows[0]["row_id"]
        timings = {}
        for column, value in LINE.items():
            started = perf_counter()
            result = self.call("set_grid_cell", grid_ref=grid, row_index=0, row_id=row_id, column=column, value=value)
            timings[column] = round(perf_counter() - started, 1)
            expect(result["state"] == "updated", f"{column} was not confirmed.", result=result)
            expect(result["row_id"] == row_id, "row_id changed after an edit.", before=row_id, after=result["row_id"])
        if not self.write:
            screen = self.call("inspect_screen")
            discarded = self.screen(TRANSACTIONS, refresh=True, discard_changes=True, record_ref=screen["record_ref"])
            expect(discarded.get("discarded_changes"), "The unsaved draft was not discarded.")
            return {"cell_s": timings, "saved": False}
        screen = self.call("inspect_screen")
        saved = self.call("save_record", record_ref=screen["record_ref"])
        expect(saved["state"] == "saved" and saved.get("verification") == "persisted_edits_observed",
               "Save was not verified.", result={key: saved.get(key) for key in (
                   "state", "verification", "verified_edits", "unverified_edits", "differences")})
        # The grid cells plus the header Description.
        expect(saved.get("verified_edits") == len(LINE) + 1, "Not every edit was verified.",
               verified=saved.get("verified_edits"))
        return {"cell_s": timings, "saved": saved["record_ref"]["key"]}

    def drop_down_and_key(self):
        screen = self.screen(RATES)
        if screen.get("dirty"):
            screen = self.screen(RATES, refresh=True, discard_changes=True, record_ref=screen["record_ref"])
        expect(screen.get("record_ref"), "The rates form has no record reference.")
        self.call("invoke_action", screen_id=RATES, command="insert", scope="grid", container="gridCurrencyRateEntry",
                  record_ref=screen["record_ref"])
        grid = self.grid_ref(screen, "gridCurrencyRateEntry")
        row = self.call("read_grid", grid_ref=grid, limit=3)["rows"][0]
        target = "Divide" if row["values"].get("CuryMultDiv") != "Divide" else "Multiply"
        result = self.call("set_grid_cell", grid_ref=grid, row_index=0, row_id=row["row_id"], column="CuryMultDiv",
                           value=target)
        expect(result["state"] == "updated" and result["value"] == target, "Drop-down cell not confirmed.", result=result)
        after = self.call("inspect_screen")
        expect(after.get("record_ref") == screen["record_ref"], "The record key changed after a grid edit.",
               before=screen["record_ref"], after=after.get("record_ref"))
        discarded = self.screen(RATES, refresh=True, discard_changes=True, record_ref=after["record_ref"])
        expect(discarded.get("dirty") is False, "The test row was not discarded.")
        return {"value": target}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=Path(".local/config.json"))
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--write", action="store_true", help="Save the created document (demo sites only).")
    args = parser.parse_args()
    base = args.base_url.rstrip("/") + "/"
    with StdioSession(args.config, timeout=90) as session:
        replay = Replay(session, base, args.write)
        replay.check("connect", replay.connect)
        if not replay.tab:
            return 1
        replay.check("dirty_and_discard", replay.dirty_and_discard)
        replay.check("grid_document", replay.grid_document)
        replay.check("drop_down_and_key", replay.drop_down_and_key)
    failed = [item["check"] for item in replay.results if item["result"] != "pass"]
    print(json.dumps({"summary": "fail" if failed else "pass", "failed": failed}), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

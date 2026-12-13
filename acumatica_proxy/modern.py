import asyncio
from time import perf_counter
from urllib.parse import urljoin, urlencode
from uuid import uuid4

from acumatica_contract import OperationError, json_bytes

from . import metrics
from .sites import CONTEXT_SCRIPT, DOM, origin_for, parse_url, screen_id


SCRIPT = (DOM / "modern.js").read_text(encoding="utf-8")
CONTEXT = ("tenant", "company", "branch")
IDENTITY = ("name", "view", "container", "label", "role")
TRANSIENT = {"cdp_command_failed", "page_evaluation_failed", "chrome_timeout"}
TERMINAL = {"login_required", "unsaved_changes", "access_denied", "unsupported_ui", "manual_dialog"}
SCREEN_ACTIONS = {
    ("CS100000", "form"): {"Insert": "Modify", "RequestValidation": "Enable"},
    ("PM301000", "form"): {"Activate": "Activate"},
    ("PM301000", "grid"): {"ActivateTasks": "Activate Tasks", "ViewRevenueTransactions": "View Transactions"},
}


def identity(item):
    return tuple(item.get(name, "") for name in IDENTITY)


def is_control(candidate, ref):
    return (all(not ref[scope] or candidate[scope].casefold() == ref[scope].casefold()
                for scope in ("view", "container")) and
            ((ref["name"] and candidate["name"].casefold() == ref["name"].casefold()) or
             (not ref["name"] and candidate["label"].casefold() == ref["label"].casefold()
              and candidate["role"] == ref["role"])))


def changed_fields(before, after):
    observed = {identity(field): field["value"] for field in before.get("fields", [])}
    return [{"field_ref": field["ref"], "previous": observed[identity(field)], "value": field["value"]}
            for field in after.get("fields", [])
            if identity(field) in observed and observed[identity(field)] != field["value"]]


class Modern:
    def __init__(self, sites, config):
        self.sites = sites
        self.keys = {"PM301000": ["Project.ContractCD"], "AR301000": ["Document.DocType", "Document.RefNbr"]}
        keys = config.data.get("record_keys", {})
        if not isinstance(keys, dict):
            raise ValueError("record_keys must map a ScreenID to visible key fields.")
        for screen, fields in keys.items():
            if (not screen_id(screen) or not isinstance(fields, list) or not 1 <= len(fields) <= 12
                    or not all(isinstance(field, str) and 1 <= len(field) <= 256 for field in fields)
                    or len(set(fields)) != len(fields)):
                raise ValueError("record_keys must map each ScreenID to one to twelve distinct fields.")
            self.keys[screen_id(screen)] = fields
        self.context = config.data.get("context_selectors", {})
        if (not isinstance(self.context, dict) or set(self.context) - set(CONTEXT)
                or not all(isinstance(val, str) and 1 <= len(val) <= 256 for val in self.context.values())):
            raise ValueError("context_selectors must map tenant, company, or branch to a visible CSS selector.")

    def tab(self, tab_id):
        return self.sites.browsers.get_tab(tab_id)

    async def current_base(self, tab):
        site = tab.site or await self.sites.probe(tab, "", current=True)
        if not site:
            raise OperationError("site_unconfirmed", "Open a recognized Acumatica site and wait for Chrome.")
        return site["base_url"]

    async def read(self, tab, base, want, **options):
        if tab.dialog:
            return {"state": "unsaved_changes" if tab.dialog == "beforeunload" else "manual_dialog",
                    "dialog": tab.dialog}
        payload = {"base": base, "want": want, "keys": self.keys, "context": self.context, **options}
        result = await tab.evaluate(f"({SCRIPT})({json_bytes(payload).decode()}, {CONTEXT_SCRIPT})",
                                    origin=origin_for(parse_url(base)))
        if not isinstance(result, dict):
            raise OperationError("screen_unavailable", "Wait for the Modern UI screen to finish loading.")
        return result

    async def snapshot(self, tab, base, target=None):
        data = await self.read(tab, base, "snapshot", **({"target": target} if target else {}))
        core = {"tab_id": tab.id, "base_url": base, "screen_id": data.get("screen_id")}
        key = self.record_key(data)
        context = data.get("context", {})
        draft = tab.draft
        settled = data["state"] == "ready" and not data.get("dialog") and not data.get("busy")
        if draft:
            changed_site_or_screen = draft["base"] != base or core["screen_id"] not in (None, draft["screen"])
            changed_record = key and draft["key"] not in (None, key) and not draft["key_pending"]
            if (changed_site_or_screen or data["state"] in {"login_required", "access_denied", "unsupported_ui"}
                    or (settled and (draft["context"] != context or changed_record))):
                tab.draft = draft = None
        if not settled or (draft and draft["key"] is not None and not key and not data.get("new_record")):
            draft = None
        if data.get("state") == "ready" and core["screen_id"]:
            for item in data["fields"] + data["grids"]:
                item["ref"] = {**core, **{name: item[name] for name in IDENTITY}}
                if key:
                    item["ref"]["record_key"] = key
                if draft:
                    item["ref"]["draft_id"] = draft["id"]
        draft_key = {name: "<NEW>" for name in self.keys.get(core["screen_id"], [])} if draft else None
        key_for_save = key or draft_key
        if key_for_save and data.get("modern", data["state"] == "ready") and not data.get("dialog"):
            record_ref = {**core, "key": key_for_save, **{name: context.get(name) for name in CONTEXT}}
            if draft:
                record_ref["draft_id"] = draft["id"]
        else:
            record_ref = None
        result = {**data, **core, "record_ref": record_ref}
        result["tab_id"] = tab.id
        return result

    def record_key(self, data):
        observed = data.get("record", {})
        required = self.keys.get(data.get("screen_id"))
        if required and all(observed.get(name) for name in required):
            return observed
        return None

    @staticmethod
    def require_ready(data, *, allow_dialog=False):
        state = data["state"]
        if state != "ready":
            message = {
                "unsupported_ui": "Open the screen in Acumatica Modern UI.",
                "unsaved_changes": "Resolve the unsaved-changes dialog in Chrome.",
                "login_required": "Complete sign-in in Chrome or use a configured training profile.",
                "record_context_changed": "The record or business context changed. Inspect the screen again.",
                "screen_changed": "The screen changed. Inspect the current screen again.",
                "tab_site_changed": "The tab navigated away from the verified site.",
            }.get(state, "Inspect the current Acumatica screen in Chrome.")
            raise OperationError(state, message)
        if data.get("dialog") and not allow_dialog:
            raise OperationError("manual_dialog", "Resolve the active dialog in Chrome before continuing.",
                                 dialog=data["dialog"])

    @staticmethod
    def require_point(data, name, *, allow_dialog=False):
        Modern.require_ready(data, allow_dialog=allow_dialog)
        if not data.get("point"):
            choices = data.get("candidates", [])
            if len(choices) > 1:
                raise OperationError("ambiguous_control", f"Several controls match {name}.", candidates=choices)
            raise OperationError("control_unavailable", f"The {name} control is unavailable or covered.")
        return data["point"]

    def guard_reference(self, tab, base, before, ref):
        if (ref["tab_id"] != tab.id or ref["base_url"] != base or ref["screen_id"] != before["screen_id"]
                or ref.get("record_key") != self.record_key(before)
                or ref.get("draft_id") != (tab.draft["id"] if tab.draft else None)):
            raise OperationError("stale_reference", "Inspect the current record to obtain an up-to-date reference.")
        return {"screen": before["screen_id"], "expectedKey": self.record_key(before),
                "expectedContext": before["context"]}

    async def wait(self, collect, done, *, seconds=7, allow_terminal=True, phase=None):
        start = perf_counter()
        deadline = asyncio.get_running_loop().time() + seconds
        last = None
        interval = 0.075
        try:
            while asyncio.get_running_loop().time() < deadline:
                try:
                    last = await collect()
                except OperationError as error:
                    if error.details["code"] not in TRANSIENT:
                        raise
                else:
                    if (allow_terminal and last["state"] in TERMINAL) or done(last):
                        return last, True
                await asyncio.sleep(min(interval, max(0, deadline - asyncio.get_running_loop().time())))
                interval = min(interval * 1.5, 0.3)
            return last, False
        finally:
            metrics.elapsed("ui_wait_ms", start)
            if phase:
                metrics.elapsed(phase, start)

    async def inspect_screen(self, tab_id, target=None):
        tab = self.tab(tab_id)
        async with tab.lock:
            base = await self.current_base(tab)
            return await self.snapshot(tab, base, target)

    async def invoke_action(self, tab_id, screen_id, command, scope="form", container=None, record_ref=None):
        screen_id = screen_id.upper()
        choices = SCREEN_ACTIONS.get((screen_id, scope), {})
        approved = [(name, title) for name, title in choices.items()
                    if command.casefold() in {name.casefold(), title.casefold()}]
        if len(approved) != 1:
            raise OperationError("action_not_supported", "Use a command approved for the active screen and toolbar.")
        name, caption = approved[0]
        if scope == "grid" and not container:
            raise OperationError("action_scope_required", "Supply the grid container for a grid command.")
        if screen_id == "PM301000" and not record_ref:
            raise OperationError("action_scope_required", "Supply the observed project record reference.")
        tab = self.tab(tab_id)
        async with tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base)
            self.require_ready(before)
            if before["screen_id"] != screen_id or before["record_ref"] != record_ref:
                raise OperationError("record_context_changed", "Inspect the intended screen and supply its current record reference.")

            async def read():
                return await self.read(tab, base, "command", screen=screen_id, expectedContext=before["context"],
                                       expectedKey=self.record_key(before), command=name, caption=caption,
                                       scope=scope, container=container)

            choice = await read()
            self.require_ready(choice)
            if choice.get("opener"):
                await tab.click(choice["opener"])
                choice, _ = await self.wait(read, lambda item: item.get("point") or item.get("menu_ready")
                                             or item.get("dialog"), seconds=2)
            point = self.require_point(choice or before, "scoped command")
            output = {"tab_id": tab_id, "screen_id": screen_id, "command": name}
            try:
                await tab.click(point)
                after, observed = await self.wait(lambda: self.snapshot(tab, base), lambda item:
                    item.get("dialog") or item.get("errors") != before["errors"] or
                    item.get("screen_id") != screen_id or item.get("record_ref") != before["record_ref"] or
                    bool(changed_fields(before, item)) or item.get("save_enabled") != before["save_enabled"],
                    seconds=2.5)
            except OperationError:
                return {**output, "state": "action_unconfirmed", "outcome": "unknown"}
            if not observed or not after:
                return {**output, "state": "action_dispatched", "outcome": "unknown"}
            if after.get("errors") and after["errors"] != before["errors"]:
                return {**output, "state": "validation_failed", "errors": after["errors"]}
            return {**output, "state": "observed_transition", "outcome": "unknown",
                    "observed_screen_id": after.get("screen_id"), "dialog": after.get("dialog"),
                    "changed_fields": changed_fields(before, after)[:12]}

    async def select_tab(self, tab_id, screen_id, tab_name, container=None):
        screen_id = screen_id.upper()
        tab = self.tab(tab_id)
        async with tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base, {"kind": "tabs", "limit": 1})
            self.require_ready(before)
            if before["screen_id"] != screen_id:
                raise OperationError("screen_changed", "Inspect the expected screen before selecting its tab.")

            async def observe():
                return await self.read(tab, base, "screen_tab", screen=before["screen_id"],
                                       expectedKey=self.record_key(before), expectedContext=before["context"],
                                       name=tab_name, container=container)

            def available(data):
                return (data.get("selected") or data.get("ambiguous") or data.get("point") or
                        data.get("overflow_point") or data.get("dialog") or data["state"] != "ready")

            async with tab.browser.input_lock:
                target = await observe()
                self.require_ready(target)
                if target.get("foreground") is False and not (target.get("selected") or target.get("ambiguous")):
                    await tab.command("Page.bringToFront")
                    target = await observe()
                    self.require_ready(target)
                if not available(target) and (target.get("candidates") or target.get("busy")):
                    target, _ = await self.wait(observe, available, seconds=1.2, phase="screen_tab_ready_ms")
                    target = target or before
                    self.require_ready(target)
                if target.get("selected"):
                    return {"tab_id": tab_id, "screen_id": screen_id, "state": "unchanged",
                            "screen_tab": target["screen_tab"]}
                if target.get("overflow_point"):
                    await tab.click(target["overflow_point"])
                    target, _ = await self.wait(observe, lambda result: result.get("point") or
                                                result.get("menu_open") or result.get("dialog") or
                                                result.get("state") in {"screen_changed", "record_context_changed"},
                                                seconds=2)
                target = target or before
                if target.get("ambiguous"):
                    raise OperationError("ambiguous_control", "Several screen tabs match. Supply their tab bar container.",
                                         candidates=target["candidates"])
                point = self.require_point(target, "screen tab")
                try:
                    await tab.click(point)
                except OperationError:
                    return {"tab_id": tab_id, "screen_id": screen_id,
                            "state": "tab_selection_unconfirmed", "outcome": "unknown"}
            try:
                observed, confirmed = await self.wait(
                    observe, lambda result: (result.get("selected") and not result.get("busy")) or result.get("dialog")
                    or result.get("state") in {"screen_changed", "record_context_changed"})
            except OperationError:
                observed, confirmed = None, False
            if observed and observed.get("dialog"):
                return {"tab_id": tab_id, "screen_id": screen_id, "state": "manual_dialog",
                        "dialog": observed["dialog"], "outcome": "unknown"}
            if confirmed and observed and observed.get("selected"):
                return {"tab_id": tab_id, "screen_id": screen_id, "state": "selected",
                        "screen_tab": observed["screen_tab"]}
            return {"tab_id": tab_id, "screen_id": screen_id,
                    "state": "tab_selection_unconfirmed", "outcome": "unknown"}

    @staticmethod
    def dirty(tab, snapshot):
        return snapshot.get("dirty") is True or (snapshot.get("dirty") is not False and
                                                tab.observed_dirty == snapshot.get("record_ref") and
                                                tab.observed_dirty is not None)

    async def open_screen(self, tab_id, screen_id, refresh=False):
        tab = self.tab(tab_id)
        requested = screen_id.upper()
        async with tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base)
            if before["state"] in TERMINAL:
                return before
            same_screen = before["screen_id"] == requested
            if same_screen and not refresh and before["state"] == "ready" and not before["busy"]:
                return before
            if self.dirty(tab, before):
                return {**before, "state": "unsaved_changes"}
            if before["state"] != "screen_loading":
                self.require_ready(before)
            epoch = tab.navigation_epoch
            reloading = same_screen and refresh
            expected_key = self.record_key(before) if reloading else None
            if reloading:
                try:
                    await tab.command("Page.reload")
                except OperationError as error:
                    if not tab.dialog and error.details["code"] != "chrome_timeout":
                        raise
                tab.world = None
            elif not same_screen:
                link = await self.read(tab, base, "screen_link", destination=requested)
                if link.get("point"):
                    await tab.click(link["point"])
                else:
                    try:
                        outcome = await tab.command("Page.navigate", {"url": urljoin(base, "Main") + "?" +
                                                                     urlencode({"ScreenId": requested})})
                    except OperationError as error:
                        if not tab.dialog and error.details["code"] != "chrome_timeout":
                            raise
                    else:
                        if outcome.get("errorText") and not tab.dialog:
                            raise OperationError("navigation_failed", "Chrome could not open the requested screen.")
            def arrived(data):
                return (data.get("screen_id") == requested and data["state"] == "ready" and not data["busy"]
                        and (not reloading or tab.navigation_epoch != epoch)
                        and (not expected_key or (self.record_key(data) == expected_key and
                                                  data.get("context") == before["context"])))

            _, completed = await self.wait(lambda: self.read(tab, base, "screen_state"), arrived,
                                           seconds=22, phase="navigation_ready_ms")
            result = await self.snapshot(tab, base)
            if result["state"] in TERMINAL or (completed and arrived(result)):
                return result
            return {**result, "state": "navigation_unconfirmed", "requested_screen_id": requested,
                    **({"requested_key": expected_key} if expected_key else {})}

    async def adopt_draft(self, tab, base, snapshot):
        if not tab.draft:
            tab.draft = {"id": uuid4().hex, "base": base, "screen": snapshot["screen_id"],
                         "context": snapshot["context"], "key": self.record_key(snapshot), "key_pending": False}
        return {**await self.snapshot(tab, base), "state": "new_record"}

    async def new_record(self, tab_id):
        tab = self.tab(tab_id)
        async with tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base)
            self.require_ready(before)
            if before["new_record"] or (tab.draft and before["record_ref"]):
                return await self.adopt_draft(tab, base, before)
            if tab.draft:
                raise OperationError("draft_context_unconfirmed", "Wait for the current draft to become visible.")
            if self.dirty(tab, before):
                return {**before, "state": "unsaved_changes"}
            command = await self.read(tab, base, "insert", screen=before["screen_id"],
                                      expectedContext=before["context"], expectedKey=self.record_key(before),
                                      allowGrid=before["screen_kind"] == "grid")
            point = self.require_point(command, "form Insert")
            prior_tabs = {candidate.target_id for candidate, _ in await tab.browser.targets()}
            await tab.click(point)

            deadline = asyncio.get_running_loop().time() + 8
            while asyncio.get_running_loop().time() < deadline:
                after, _ = await self.wait(lambda: self.snapshot(tab, base),
                                           lambda result: result.get("new_record"), seconds=0.5)
                if after and after["state"] in TERMINAL:
                    return after
                if after and after.get("new_record") and after["state"] == "ready":
                    return await self.adopt_draft(tab, base, after)
                candidates = [candidate for candidate, _ in await tab.browser.targets()
                              if candidate.target_id not in prior_tabs and candidate.opener_id == tab.target_id]
                if len(candidates) > 1:
                    raise OperationError("record_tab_ambiguous", "Chrome opened several tabs after Insert.", "unknown")
                if candidates:
                    async with candidates[0].lock:
                        draft, _ = await self.wait(lambda: self.snapshot(candidates[0], base),
                                                   lambda result: result.get("new_record"), seconds=4)
                        if draft and draft["state"] in TERMINAL:
                            return draft
                        if draft and draft.get("new_record") and draft["state"] == "ready":
                            return await self.adopt_draft(candidates[0], base, draft)
                await asyncio.sleep(0.25)
            return {"tab_id": tab.id, "state": "new_record_unconfirmed", "outcome": "unknown"}

    async def field_target(self, tab, base, before, field_ref, *, lookup=False):
        self.require_ready(before)
        guard = self.guard_reference(tab, base, before, field_ref)
        return await self.read(tab, base, "field", ref=field_ref, lookup=lookup, **guard)

    @staticmethod
    def field_entry(data, field_ref):
        candidates = [item for item in data.get("fields", []) if is_control(item, field_ref)]
        return candidates[0] if len(candidates) == 1 else None

    async def finish_edit(self, tab, base, before, ref, expected, *, key_edit=False):
        prior = None

        def same_record(data):
            return (data.get("screen_id") == before.get("screen_id") and data.get("context") == before.get("context")
                    and (key_edit or data.get("record_ref") == before.get("record_ref")))

        def accepted(data):
            nonlocal prior
            if data.get("errors") and data["errors"] != before.get("errors"):
                return True
            field = self.field_entry(data, ref)
            if (not field or data.get("dialog") or data["busy"] or tab.network
                    or not same_record(data)):
                prior = None
                return False
            observed = field["value"]
            if observed != expected:
                return False
            signature = [item["value"] for item in data["fields"]]
            stable = signature == prior
            prior = signature
            return stable

        result, settled = await self.wait(lambda: self.snapshot(tab, base), accepted)
        if result is None:
            raise OperationError("edit_unconfirmed", "The screen did not return after the input.", "unknown")
        if result["state"] in TERMINAL:
            return result
        changes = changed_fields(before, result)
        if settled and key_edit and tab.draft:
            tab.draft["key"] = self.record_key(result)
        if changes and same_record(result):
            tab.observed_dirty = result.get("record_ref")
        state = ("validation_failed" if result.get("errors") and result["errors"] != before.get("errors")
                 else "updated" if settled else "edit_unconfirmed")
        return {"tab_id": tab.id, "state": state, "changed_fields": changes,
                "validation": result.get("errors", []), "screen": result}

    async def set_field(self, tab_id, field_ref, value):
        tab = self.tab(tab_id)
        async with tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base)
            await tab.observe_network()
            target = await self.field_target(tab, base, before, field_ref)
            self.require_ready(target)
            if target.get("editor_kind") == "choice" and isinstance(value, str):
                return await self.select_field_choice(tab, base, before, field_ref, value)
            point = self.require_point(target, "field")
            editor = target.get("editor", "").lower()
            key_edit = bool(tab.draft and any(name.casefold() in
                            (field_ref["name"].casefold(), (field_ref["view"] + "." + field_ref["name"]).casefold())
                            for name in self.keys.get(before["screen_id"], [])))
            if editor == "checkbox":
                if type(value) is not bool:
                    raise OperationError("invalid_field_value", "Pass a boolean for this checkbox.")
                if target["value"] == value:
                    return {"tab_id": tab.id, "state": "unchanged", "changed_fields": [], "screen": before}
                await tab.click(point)
                expected = value
            elif editor in ("text", "search", "number", "tel", "email", "url", "textarea", "div", "span"):
                if type(value) is bool:
                    raise OperationError("invalid_field_value", "Pass a value accepted by the visible editor.")
                expected = "" if value is None else str(value).strip()
                if target["value"] == expected:
                    return {"tab_id": tab.id, "state": "unchanged", "changed_fields": [], "screen": before}
                if key_edit:
                    tab.draft["key_pending"] = True
                try:
                    await tab.enter_text(point, "" if value is None else str(value))
                    await tab.key("Tab")
                    return await self.finish_edit(tab, base, before, field_ref, expected, key_edit=key_edit)
                finally:
                    if key_edit and tab.draft:
                        tab.draft["key_pending"] = False
            else:
                raise OperationError("unsupported_editor", "Use the field's lookup or edit it in Chrome.")
            return await self.finish_edit(tab, base, before, field_ref, expected)

    async def select_field_choice(self, tab, base, before, ref, value):
        guard = self.guard_reference(tab, base, before, ref)

        async def choice():
            return await self.read(tab, base, "field_choice", ref=ref, value=value, **guard)

        target = await choice()
        self.require_ready(target)
        if target.get("opener"):
            await tab.click(target["opener"])
            target, _ = await self.wait(choice, lambda observation: observation.get("open") or observation.get("dialog"),
                                        seconds=2)
        self.require_ready(target or before)
        if not target or target.get("anchors") != 1 or not target.get("point"):
            raise OperationError("field_option_unresolved", "Select an exact visible option for this field.",
                                 candidates=(target or {}).get("candidates", []))
        if target.get("selected"):
            return {"tab_id": tab.id, "state": "unchanged", "changed_fields": [], "screen": before}
        if target.get("native"):
            if target["index"] > 40:
                raise OperationError("field_option_unresolved", "Use the native picker for this distant option.")
            await tab.choose_native(target["point"], target["index"])
        else:
            await tab.click(target["point"])
        return await self.finish_edit(tab, base, before, ref, target["display"])

    async def begin_lookup(self, tab, base, field_ref, key=None):
        before = await self.snapshot(tab, base)

        async def read():
            return await self.read(tab, base, "lookup", screen=field_ref["screen_id"], key=key)

        if before.get("dialog") and tab.lookup and tab.lookup["ref"] == field_ref and tab.lookup["base"] == base:
            current = await read()
            if (current.get("dialog"), current.get("dialog_id")) == tab.lookup["dialog"]:
                return tab.lookup["before"], current
        await tab.observe_network()
        target = await self.field_target(tab, base, before, field_ref, lookup=True)
        await tab.click(self.require_point(target, "lookup button"))
        opened, confirmed = await self.wait(read, lambda data: data.get("lookup_present") and data.get("dialog"),
                                            seconds=4, phase="lookup_dialog_ms")
        if not confirmed:
            raise OperationError("lookup_unavailable", "The selector dialog did not open.", "unknown")
        self.require_ready(opened, allow_dialog=True)
        tab.lookup = {"ref": field_ref, "base": base, "before": before,
                      "dialog": (opened.get("dialog"), opened.get("dialog_id"))}
        return before, opened

    async def lookup_rows(self, tab, base, opened, key=None):
        async def observe():
            result = await self.read(tab, base, "lookup", screen=opened["screen_id"], key=key)
            self.require_ready(result, allow_dialog=True)
            if (result.get("dialog"), result.get("dialog_id")) != (opened.get("dialog"), opened.get("dialog_id")):
                raise OperationError("lookup_context_changed", "Inspect the active selector dialog.")
            return result

        def loaded(data):
            return data.get("rows_state") in ("rendered", "empty") and not tab.network

        if loaded(opened):
            return opened, observe
        result, settled = await self.wait(observe, loaded, seconds=4, phase="lookup_rows_ms")
        if not settled:
            raise OperationError("lookup_loading", "The selector is still loading. Check the same dialog again.")
        return result, observe

    async def open_lookup(self, tab_id, field_ref):
        tab = self.tab(tab_id)
        async with tab.lock:
            base = await self.current_base(tab)
            _, opened = await self.begin_lookup(tab, base, field_ref)
            opened, _ = await self.lookup_rows(tab, base, opened)
            return {"tab_id": tab.id, "state": "lookup_open", "field_ref": field_ref,
                    "keys": opened.get("keys", []), "coverage": "rendered_rows", "dialog": opened.get("dialog"),
                    "rows_state": opened["rows_state"]}

    async def select_lookup(self, tab_id, field_ref, key):
        tab = self.tab(tab_id)
        async with tab.lock:
            base = await self.current_base(tab)
            before, opened = await self.begin_lookup(tab, base, field_ref, key)
            result, observe = await self.lookup_rows(tab, base, opened, key)
            if not (result.get("matches") or result.get("search_point")):
                # The first rendered rows can precede the key cells and the search input.
                result, _ = await self.wait(observe, lambda data: not data["busy"] and not tab.network and
                                            (data.get("matches") or data.get("search_point")),
                                            seconds=1.2, phase="lookup_controls_ms")
                if not result or result.get("rows_state") == "loading":
                    raise OperationError("lookup_loading", "The selector is still loading. Check the same dialog again.")
            if not result.get("matches"):
                if not result.get("search_point"):
                    raise OperationError("lookup_key_unconfirmed", "Use the selector's grid filters or paging to verify the exact key.")
                initial_rows = result["rows_state"]
                network_epoch = tab.network_epoch
                await tab.enter_text(result["search_point"], key)
                await tab.key("Enter")

                def search_result(data):
                    return (data.get("search_value") == key and not data["busy"] and not tab.network and
                            (data.get("matches") or (data["rows_state"] == "empty" and
                             (initial_rows != "empty" or tab.network_epoch != network_epoch))))

                result, settled = await self.wait(observe, search_result, seconds=4, phase="lookup_search_ms")
                if not settled:
                    raise OperationError("lookup_key_unconfirmed", "The search did not verify an exact key in the rendered rows.")
                if result["rows_state"] == "empty":
                    raise OperationError("lookup_key_not_found", "The selector search reported no results for the supplied key.")
            if result["matches"] != 1:
                raise OperationError("ambiguous_lookup_key", "The lookup contains multiple exact matches.")
            await tab.click(self.require_point(result, "lookup result", allow_dialog=True),
                            count=2 if result.get("double") else 1)
            tab.lookup = None
            if before["screen_id"] == "PM301000" and field_ref["name"].casefold() == "templateid":
                outcome, _ = await self.wait(lambda: self.read(tab, base, "template_proceed", screen="PM301000"),
                                              lambda data: data.get("point") or
                                              (not data.get("dialog") and not data.get("busy") and not tab.network),
                                              seconds=2.5)
                if outcome and outcome.get("point"):
                    await tab.click(outcome["point"])
            return await self.finish_edit(tab, base, before, field_ref, key)

    async def save_record(self, tab_id, record_ref):
        tab = self.tab(tab_id)
        async with tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base)
            self.require_ready(before)
            if before["record_ref"] != record_ref:
                raise OperationError("record_context_changed", "Inspect the expected record to obtain its current reference.")
            if before["dirty"] is False and not record_ref.get("draft_id"):
                return {"tab_id": tab.id, "state": "unchanged", "record_ref": record_ref}
            await tab.observe_network()
            actual_key = self.record_key(before)
            target = await self.read(tab, base, "save", screen=record_ref["screen_id"],
                                     expectedKey=actual_key, requiresDraft=not actual_key,
                                     expectedContext={name: record_ref[name] for name in CONTEXT})
            point = self.require_point(target, "form Save")

            automatic_key = (record_ref.get("draft_id") or before.get("new_record")) and (
                not actual_key or "<NEW>" in actual_key.values())

            def observed(data):
                if (data["state"] != "ready" or data.get("screen_id") != before["screen_id"]
                        or data.get("context") != before["context"]
                        or data.get("busy") or data.get("dialog")):
                    return False
                observed_key = self.record_key(data)
                generated_key = (automatic_key and observed_key and observed_key != actual_key and
                                 "<NEW>" not in observed_key.values())
                if generated_key:
                    return data.get("dirty") is not True and (not data.get("new_record") or not data["save_enabled"])
                if observed_key != actual_key or tab.network:
                    return False
                return (data.get("errors") and data["errors"] != before["errors"] or
                        data.get("save_status") in ("saved", "success") and data["save_status"] != before["save_status"] or
                        before["dirty"] is True and data.get("dirty") is False or
                        before["save_enabled"] and data.get("save_enabled") is False and data.get("dirty") is not True)

            try:
                await tab.click(point)
                result, confirmed = await self.wait(lambda: self.read(tab, base, "screen_state"), observed,
                                                    phase="save_completion_ms")
            except OperationError:
                result, confirmed = None, False
            if not confirmed:
                try:
                    result = await self.read(tab, base, "screen_state")
                    confirmed = observed(result)
                except OperationError:
                    result, confirmed = None, False
            if result and result["state"] in TERMINAL:
                return {**await self.snapshot(tab, base), "outcome": "unknown"}
            if not confirmed:
                return {"tab_id": tab.id, "state": "save_unconfirmed", "outcome": "unknown",
                        "record_ref": record_ref, "action": "Inspect the same tab for the saved key and values."}
            if result.get("errors") and result["errors"] != before["errors"]:
                return {"tab_id": tab.id, "state": "validation_failed", "record_ref": record_ref,
                        "validation": result["errors"]}
            tab.observed_dirty = None
            tab.draft = None
            persisted = await self.snapshot(tab, base)
            return {"tab_id": tab.id, "state": "saved", "record_ref": persisted["record_ref"],
                    "verification": "observed_save_completion", "screen": persisted}

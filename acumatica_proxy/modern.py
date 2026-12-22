import asyncio
from contextlib import nullcontext
import re
from time import perf_counter
from urllib.parse import urljoin, urlencode
from uuid import uuid4

from acumatica_contract import OperationError, json_bytes

from . import metrics, request_deadline
from .sites import CONTEXT_SCRIPT, DOM, base_for, origin_for, parse_url, screen_id
from .text_input import DOM_TEXT_INPUT, enter_text, focus_scope
from .values import equivalent


SCRIPT = (DOM / "modern.js").read_text(encoding="utf-8")
PAGE_STATE = (DOM / "page_state.js").read_text(encoding="utf-8")
# Reads that do not compute the common screen state and need no application state.
APP_STATE_SKIP = {"text_guard_status"}
# Reads that report or match grid rows. They receive the grid view models' row identities.
GRID_MODEL_READS = {"grid_read", "grid_cell", "grid_row_target", "command"}
CONTEXT = ("tenant", "company", "branch")
IDENTITY = ("name", "view", "container", "label", "role")
TRANSIENT = {"cdp_command_failed", "page_evaluation_failed", "chrome_timeout"}
TERMINAL = {"login_required", "unsaved_changes", "access_denied", "unsupported_ui", "manual_dialog",
            "tab_site_changed", "screen_unavailable"}
# Commands that release documents, start mass processing, or remove or void data. The backend refuses them unless the
# operator lists the command in action_policy.allow. Every other rendered command is dispatched through its toolbar.
GRID_DELETE_COMMANDS = {"delete", "deleterow", "deleteall"}
RESTRICTED_COMMANDS = GRID_DELETE_COMMANDS | {"release", "releaseall", "process", "processall", "void", "voiddocument",
                       "reverse", "reversedocument"}
ACTION_SCOPES = ("form", "grid", "dialog")
# Operator policy profiles. A profile names which restricted commands it unlocks. read_only refuses every change.
PROFILES = {"read_only": set(), "edit": set(),
            "edit_and_process": {"release", "releaseall", "process", "processall"},
            "full": RESTRICTED_COMMANDS}
DEFAULT_PROFILE = "full"
NAVIGATION_SECONDS = 22
# Persistence verification needs the navigation budget and time for a targeted reread.
PERSISTENCE_CHECK_SECONDS = NAVIGATION_SECONDS + 4
MIN_PERSISTENCE_CHECK_SECONDS = 3
# Commands that only move between records or reload the screen. They stay available in a read-only tab.
READ_SAFE_COMMANDS = {"first", "previous", "prev", "next", "last", "refresh"}
READ_SAFE_DIALOG_REPLIES = {"cancel", "close", "no"}


def command_token(value):
    return "".join(character for character in str(value).casefold() if character.isalnum())


def identity(item):
    return tuple(item.get(name, "") for name in IDENTITY)


def is_control(candidate, ref):
    return (all(not ref[scope] or candidate[scope].casefold() == ref[scope].casefold()
                for scope in ("view", "container")) and
            ((ref["name"] and candidate["name"].casefold() == ref["name"].casefold()) or
             (not ref["name"] and candidate["label"].casefold() == ref["label"].casefold()
              and candidate["role"] == ref["role"])))


def field_key(field):
    """A field is identified by name, view and container. Label and role identify it only when it has no name."""
    if field["name"]:
        return field["name"], field["view"], field["container"]
    return field["label"], field["role"]


def changed_fields(before, after):
    """Return the fields whose value changed."""
    observed = {field_key(field): field for field in before.get("fields", [])}
    changes = []
    for field in after.get("fields", []):
        prior = observed.get(field_key(field))
        if prior and field_value(prior) != field_value(field):
            changes.append({**{name: field[name] for name in ("name", "view", "container", "label")},
                            "previous": prior["value"], "value": field["value"]})
    return changes


def field_value(field):
    return field["value"] if field.get("selected_key") is None else field["selected_key"]


def same_screen_ref(given, verified):
    """Compare a caller's shared screen reference with the verified one on the identity that matters."""
    names = ("tab_id", "base_url", "screen_id", "context")
    return bool(given and verified) and all(given.get(name) == verified.get(name) for name in names)


def edit_context(reference):
    if not reference:
        return None
    identity = {name: reference.get(name) for name in ("base_url", "screen_id", *CONTEXT)}
    return {**identity, "record": reference.get("draft_id") or reference.get("key")}


def grid_changes(before, after):
    """Summarize changes in the rendered grid windows."""
    known = {(grid["id"], grid["name"]): grid for grid in before.get("grid_state") or []}
    changes = []
    for grid in after.get("grid_state") or []:
        prior = known.get((grid["id"], grid["name"]))
        if prior and (prior["rows"], prior["sig"]) != (grid["rows"], grid["sig"]):
            added = sorted(set(grid["indexes"]) - set(prior["indexes"]))
            removed = sorted(set(prior["indexes"]) - set(grid["indexes"]))
            changes.append({"grid": grid["name"], "container": grid["container"], "rows": grid["rows"],
                            "previous_rows": prior["rows"],
                            **({"rendered_content_changed": True} if prior["sig"] != grid["sig"] and
                               grid["rows"] == prior["rows"] and not (added or removed) else {}),
                            **({"added_indexes": added[:8]} if added else {}),
                            **({"removed_indexes": removed[:8]} if removed else {})})
    return changes


COMPACT = ("state", "screen_id", "context", "record", "record_ref", "ref", "form", "hint", "busy", "new_record", "record_settling",
           "dirty", "save_status", "save_enabled", "errors", "warnings", "dialog", "dialog_id", "dialog_detail",
           "draft_reused", "discarded_changes", "validation_coverage", "validation_truncated")
COMPACT += ("abandoned_dialog_ref", "pending_reply_abandoned", "previous_outcome", "dialog_kind", "recovery_record_ref",
            "recovered_prompt", "recovery_screen_ref", "requested_screen_id", "requested_key")


def compact(screen):
    """Summarize a snapshot for a mutation result. Use inspect_screen for fields, grids, and actions."""
    return {name: screen[name] for name in COMPACT if name in screen}


class Modern:
    def __init__(self, sites, config):
        self.sites = sites
        self.keys = {}
        keys = config.data.get("record_keys", {})
        if not isinstance(keys, dict):
            raise ValueError("record_keys must map a ScreenID to visible key fields.")
        for screen, fields in keys.items():
            if (not screen_id(screen) or not isinstance(fields, list) or not 1 <= len(fields) <= 12
                    or not all(isinstance(field, str) and 1 <= len(field) <= 256 for field in fields)
                    or len(set(fields)) != len(fields)):
                raise ValueError("record_keys must map each ScreenID to one to twelve distinct fields.")
            self.keys[screen_id(screen)] = fields
        self.new_symbols = config.data.get("new_record_symbols", ["<NEW>"])
        if not isinstance(self.new_symbols, list) or not all(
                isinstance(symbol, str) and symbol.strip() and len(symbol) <= 64 for symbol in self.new_symbols):
            raise ValueError("new_record_symbols must be a list of visible draft symbols.")
        policy = config.data.get("action_policy", {})
        self.profile = policy.get("profile", DEFAULT_PROFILE) if isinstance(policy, dict) else None
        if not isinstance(self.profile, str) or self.profile not in PROFILES:
            raise ValueError("action_policy.profile must be read_only, edit, edit_and_process, or full.")
        if (not isinstance(policy, dict) or set(policy) - {"allow", "deny", "profile"} or not all(
                isinstance(policy.get(kind, []), list) and all(isinstance(item, str) and 1 <= len(item) <= 256
                                                                for item in policy.get(kind, []))
                for kind in ("allow", "deny"))):
            raise ValueError("action_policy must list command names under allow and deny.")
        self.allowed_commands = ({command_token(item) for item in policy.get("allow", [])} |
                                 PROFILES[self.profile])
        self.denied_commands = {command_token(item) for item in policy.get("deny", [])}
        self.context = config.data.get("context_selectors", {})
        if (not isinstance(self.context, dict) or set(self.context) - set(CONTEXT)
                or not all(isinstance(val, str) and 1 <= len(val) <= 256 for val in self.context.values())):
            raise ValueError("context_selectors must map tenant, company, or branch to a visible CSS selector.")

    def tab(self, tab_id):
        return self.sites.browsers.get_tab(tab_id)

    async def current_base(self, tab):
        recovered = self.recovery_record(tab)
        if tab.dialog and recovered:
            return recovered["base_url"]
        site = tab.site or await self.sites.probe(tab, "", current=True)
        if not site:
            raise OperationError("site_unconfirmed", "Open a recognized Acumatica site and wait for Chrome.")
        return site["base_url"]

    @staticmethod
    def recovery_record(tab):
        previous = getattr(tab, "last_verified_record", None)
        return previous[1] if previous and previous[0] == tab.navigation_epoch else None

    @staticmethod
    def recovery_screen(tab):
        previous = getattr(tab, "last_verified_screen", None)
        return previous[1] if previous and previous[0] == tab.navigation_epoch else None

    async def read(self, tab, base, want, **options):
        if tab.dialog:
            origin = self.recovery_record(tab)
            screen = None if origin else self.recovery_screen(tab)
            return {"state": "unsaved_changes" if tab.dialog == "beforeunload" else "manual_dialog",
                    "dialog": tab.dialog, "dialog_kind": "native",
                    **({"screen_id": origin["screen_id"], "recovery_record_ref": origin} if origin else {}),
                    **({"screen_id": screen["screen_id"], "recovery_screen_ref": screen} if screen else {})}
        payload = {"base": base, "want": want, "keys": self.keys, "context": self.context,
                   "new_symbols": self.new_symbols, **options}
        link = getattr(tab, "record_link", None)
        if (link and link["base"] == base and (link["epoch"], link["network_epoch"]) ==
                (tab.navigation_epoch, tab.network_epoch) and not tab.network and
                (self.profile == "read_only" or tab.target_id in tab.browser.read_only_targets)):
            payload["linked_record"] = link["proof"]
        operation_script = "null"
        if payload.pop("track_operation", False):
            from .diagnostics import STATUS
            operation_script = STATUS
        origin = origin_for(parse_url(base))

        async def evaluate():
            return await tab.evaluate(f"({SCRIPT})({json_bytes(payload).decode()}, {CONTEXT_SCRIPT}, "
                                      f"{DOM_TEXT_INPUT}, {operation_script})", origin=origin)

        def apply(state):
            payload.pop("app_state", None)
            payload.pop("grid_models", None)
            payload.pop("toolbar_menus", None)
            if state:
                payload["app_state"] = state["screens"]
                if want == "snapshot":
                    payload["toolbar_menus"] = state["toolbars"]
                if grid_model:
                    payload["grid_models"] = state["grids"]

        grid_model = want in GRID_MODEL_READS
        state = (await self.page_state(tab, origin, grids=grid_model, toolbars=want == "snapshot")
                 if want not in APP_STATE_SKIP else None)
        apply(state)
        result = await evaluate()
        if grid_model and state and state["grids"]:
            # Row identities come from a separate main-world read. Accept them only if the grids did not change
            # while the adapter read the rendered rows; read once more, then fall back to rendered identities.
            after = await self.page_state(tab, origin, grids=True)
            if not after or after["grids"] != state["grids"]:
                apply(after)
                result = await evaluate()
                final = await self.page_state(tab, origin, grids=True)
                if not after or not final or final["grids"] != after["grids"]:
                    payload.pop("grid_models", None)
                    result = await evaluate()
        if not isinstance(result, dict):
            raise OperationError("screen_unavailable", "Wait for the Modern UI screen to finish loading.")
        return result

    @staticmethod
    async def page_state(tab, origin, *, grids=False, toolbars=False):
        """Read the screen application state in the page's main world: dirty flags, grid row identities and the
        commands of toolbar menus."""
        evaluate_page = getattr(tab, "evaluate_page", None)
        if evaluate_page is None:
            return None
        state = await evaluate_page(f"({PAGE_STATE})({json_bytes(origin).decode()}, "
                                    f"{json_bytes({'grids': grids, 'toolbars': toolbars}).decode()})")
        if not isinstance(state, dict):
            return None
        screens = [item for item in (state.get("screens") or [])[:8] if isinstance(item, dict)
                   and isinstance(item.get("url"), str) and isinstance(item.get("dirty"), bool)]
        models = [{"url": item["url"], "id": item["id"], "count": item["count"],
                   "rows": [row if isinstance(row, str) and len(row) <= 16 else None for row in item["rows"][:400]]}
                  for item in (state.get("grids") or [])[:40] if isinstance(item, dict)
                  and isinstance(item.get("url"), str) and isinstance(item.get("id"), str)
                  and type(item.get("count")) is int and isinstance(item.get("rows"), list)]
        menus = []
        for item in (state.get("toolbars") or [])[:80]:
            if not (isinstance(item, dict) and isinstance(item.get("url"), str) and isinstance(item.get("id"), str)
                    and isinstance(item.get("menu"), list)):
                continue
            entries = [{"name": entry["name"][:128], "label": entry["label"][:160], "enabled": entry["enabled"],
                        "category": entry["category"][:128] if isinstance(entry.get("category"), str) else None}
                       for entry in item["menu"][:60] if isinstance(entry, dict) and isinstance(entry.get("name"), str)
                       and isinstance(entry.get("label"), str) and isinstance(entry.get("enabled"), bool)]
            if entries:
                menus.append({"url": item["url"], "id": item["id"][:256], "menu": entries})
        return {"screens": screens, "grids": models, "toolbars": menus}

    async def snapshot(self, tab, base, target=None, *, visible_editor=None, track_operation=False):
        epoch = tab.navigation_epoch
        options = {"target": target} if target else {}
        if visible_editor:
            options["visible_editor"] = visible_editor
        if track_operation:
            options["track_operation"] = True
        data = await self.read(tab, base, "snapshot", **options)
        if data.get("blank_candidate") and not tab.network and not tab.draft:
            await asyncio.sleep(0.08)
            observed = await self.read(tab, base, "snapshot", **options)
            stable = observed.get("blank_candidate") and not tab.network and all(
                observed.get(name) == data.get(name) for name in ("screen_id", "context", "key_fields", "field_count"))
            data = {**observed, "blank_form": bool(observed.get("blank_form") or stable)}
        core = {"tab_id": tab.id, "base_url": base, "screen_id": data.get("screen_id")}
        revision = getattr(tab, "context_revision", 0)
        reference_core = {**core, "context_revision": revision} if revision else core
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
        if (data["state"] != "ready" or data.get("busy") or
                (draft and draft["key"] is not None and not key and not data.get("new_record"))):
            draft = None
        record_settling = not data.get("dialog") and not self.record_ready(data, draft=draft)
        shared = None
        if data.get("state") == "ready" and core["screen_id"] and not record_settling:
            # One reference per result. A control reference is this plus the control's name, view or container.
            shared = {**reference_core, "context": {name: context.get(name) for name in CONTEXT}}
            if key:
                shared["record_key"] = key
            if draft:
                shared["draft_id"] = draft["id"]
            if data.get("dialog_ref"):
                shared["dialog_ref"] = data["dialog_ref"]
        draft_key = {name: "<NEW>" for name in self.key_fields(data)} if draft else None
        key_for_save = key or draft_key
        if key_for_save and data.get("modern", data["state"] == "ready"):
            record_ref = {**reference_core, "key": key_for_save, **{name: context.get(name) for name in CONTEXT}}
            if draft:
                record_ref["draft_id"] = draft["id"]
        else:
            record_ref = None
        result = {**data, **core, "record_ref": record_ref, "ref": shared}
        if settled and not record_settling and epoch == tab.navigation_epoch:
            tab.last_verified_record = (epoch, record_ref) if record_ref else None
            tab.last_verified_screen = (epoch, shared) if shared else None
        if record_settling:
            result.update(record_settling=True, hint="Wait for the record identity or open a draft.")
        if shared and data.get("blank_form"):
            result.update(form="blank", hint="Use the rendered record key or navigation to open a record, or call new_record.")
        result["tab_id"] = tab.id
        if operation := result.get("operation"):
            from .diagnostics import describe_operation
            if operation.get("screen_id") == result["screen_id"]:
                result["operation"] = describe_operation(operation, tab.navigation_epoch)
            else:
                del result["operation"]
        return result

    def present(self, result, detail="summary"):
        """Return a compact summary of a snapshot unless the caller asks for the full one."""
        if detail == "full" or "fields" not in result:
            return result
        # A grid that has neither rows nor its empty marker is still loading. Report unknown, not zero.
        grids = {grid["name"]: (grid["rows"] if grid.get("loaded", True) else None)
                 for grid in result.get("grid_state") or []}
        summary = {"tab_id": result["tab_id"], **compact(result)}
        summary["key_fields"] = result.get("key_fields", [])
        summary["counts"] = {"fields": len(result["fields"]), "actions": len(result.get("actions", [])),
                             "grids": [{"name": grid["name"], "label": grid["label"], "rows": grids.get(grid["name"])}
                                       for grid in result.get("grids", [])]}
        pending = [grid["name"] for grid in result.get("grid_state") or [] if not grid.get("loaded", True)]
        if pending:
            summary["settling"] = {"grids": pending, "hint": "These grids show no rows and no empty marker yet. "
                                   "Use wait_for(grid_rows) or read the grid again before concluding it is empty."}
        summary["detail"] = "summary"
        return summary

    def key_fields(self, data):
        """Key fields of the active form: configured for its ScreenID, otherwise discovered in the rendered form."""
        return self.keys.get(data.get("screen_id")) or data.get("key_fields") or []

    def record_key(self, data):
        observed = data.get("record", {})
        required = self.key_fields(data)
        if required and all(observed.get(name) for name in required):
            return observed
        return None

    def record_ready(self, data, *, draft=None):
        return bool(data.get("screen_kind") == "grid" or not self.key_fields(data) or self.record_key(data) or draft or
                    data.get("new_record") or data.get("blank_form"))

    def control_evidence(self, base, capability, editor=None):
        versions = getattr(self.sites, "cached", {}).get(base, {})
        build = versions.get("application_build", {}).get("value")
        return {"capability": capability, **({"editor": editor} if editor else {}),
                **({"application_build": build} if build else {})}

    def check_command(self, tab_id, command, scope="form", *, tab=None, aliases=(), clean_cancel=False):
        token = command_token(command)
        tokens = {token, *(command_token(alias) for alias in aliases)}
        safe = READ_SAFE_DIALOG_REPLIES if scope == "dialog" else READ_SAFE_COMMANDS
        if scope == "form" and token == "cancel" and clean_cancel:
            safe = safe | {"cancel"}
        if tab is not None and (scope not in ("form", "dialog") or token not in safe):
            self.require_write(tab_id, tab)
        if self.denied_commands & tokens or (RESTRICTED_COMMANDS & tokens and not self.allowed_commands & tokens):
            raise OperationError("action_restricted", "The operator policy does not allow this command. "
                                 "Report it to the user instead of looking for another path.")

    def require_write(self, tab_id, tab=None):
        if self.profile == "read_only" or (tab is not None and tab.target_id in tab.browser.read_only_targets):
            raise OperationError("read_only_tab", "This tab is read-only. Report the needed change to the user "
                                 "instead of looking for another path.")

    async def set_tab_mode(self, tab_id, mode):
        tab = self.tab(tab_id)
        async with tab.lock:
            tab.browser.restrict_tab(tab.target_id)
        return {"tab_id": tab_id, "state": "read_only", "mode": mode}

    @staticmethod
    def require_ready(data, *, allow_dialog=False):
        state = data["state"]
        if state != "ready":
            message = {
                "unsupported_ui": "Open the screen in Acumatica Modern UI.",
                "unsaved_changes": "Use guarded discard for the verified record or resolve the prompt in Chrome.",
                "login_required": "Complete sign-in in Chrome or use a configured training profile.",
                "record_context_changed": "The record or business context changed. Inspect the screen again.",
                "screen_changed": "The screen changed. Inspect the current screen again.",
                "tab_site_changed": "The tab navigated away from the verified site.",
                "screen_unavailable": "The site reports that this screen is unavailable. Check menu access or feature state.",
            }.get(state, "Use inspect_screen to check the current screen state.")
            raise OperationError(state, message, **{name: data[name] for name in (
                "dialog", "dialog_kind", "recovery_record_ref", "blocking_tab_id") if data.get(name)})
        if data.get("dialog") and not allow_dialog:
            raise OperationError("manual_dialog", "A dialog is active. Respond with invoke_action(scope=\"dialog\") "
                                 "after reading its message. Ask the user to handle the dialog if manual input is required.",
                                 dialog=data["dialog"], dialog_kind=data.get("dialog_kind", "rendered"),
                                 dialog_detail=data.get("dialog_detail"))

    @staticmethod
    def require_point(data, name, *, allow_dialog=False):
        Modern.require_ready(data, allow_dialog=allow_dialog)
        if not data.get("point"):
            choices = data.get("candidates", [])
            if data.get("ambiguous", len(choices) > 1):
                raise OperationError("ambiguous_control", f"Several controls match {name}.", candidates=choices)
            evidence = {key: data[key] for key in ("obstruction", "availability") if data.get(key)}
            if choices:
                evidence["candidates"] = choices
            raise OperationError("control_unavailable", f"The {name} control is unavailable or covered.", **evidence)
        return data["point"]

    def guard_reference(self, tab, base, before, ref, *, for_write=False, allow_blank=False, argument=None):
        if for_write and (before.get("record_settling") or (before.get("blank_form") and not allow_blank)):
            raise OperationError("record_settling", "Wait for the record identity or open a draft before changing a field.")
        if for_write and (missing := [name for name in ("base_url", "context") if name not in ref]):
            raise OperationError("invalid_arguments", "Use the site and business context from the inspected reference.",
                                 missing=[f"{argument}.{name}" for name in missing] if argument else missing)
        current_key = self.record_key(before)
        blank_key = ref.get("record_key") is None and current_key and set(current_key.values()) == {"<NEW>"}
        context = {name: before["context"].get(name) for name in CONTEXT}
        if (ref["tab_id"] != tab.id or ref.get("base_url") not in (None, base)
                or ((for_write or "context_revision" in ref) and
                    ref.get("context_revision", 0) != getattr(tab, "context_revision", 0))
                or ("context" in ref and ref["context"] != context)
                or ("dialog_ref" in ref and ref["dialog_ref"] != before.get("dialog_ref"))
                or (for_write and (ref.get("base_url") != base or ref.get("context") != context))
                or ref["screen_id"] != before["screen_id"]
                # A read may name only the tab, screen and control; a write must name the exact record.
                or ((for_write or "record_key" in ref) and ref.get("record_key") != current_key and not blank_key)
                or ((for_write or "draft_id" in ref) and
                    ref.get("draft_id") != (tab.draft["id"] if tab.draft else None))):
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
                    if allow_terminal and last["state"] in TERMINAL:
                        return last, False
                    if done(last):
                        return last, True
                await asyncio.sleep(min(interval, max(0, deadline - asyncio.get_running_loop().time())))
                interval = min(interval * 1.5, 0.3)
            return last, False
        finally:
            metrics.elapsed("ui_wait_ms", start)
            if phase:
                metrics.elapsed(phase, start)

    async def inspect_screen(self, tab_id, target=None, *, locked=False):
        tab = self.tab(tab_id)
        async with nullcontext() if locked else tab.lock:
            base = await self.current_base(tab)
            return await self.snapshot(tab, base, target)

    async def press_control(self, tab_id, screen_id, label, role=None, container=None, record_ref=None, expect=None,
                            screen_ref=None, row_target=None):
        """Fallback: click one visible control of the active dialog or screen by its caption, with the same guards."""
        if role == "popup":
            if expect or container or row_target:
                raise OperationError("invalid_arguments", "Use the popup reference as the label with its screen or record reference.")
            return await self.dismiss_popup(tab_id, screen_id.upper(), label, record_ref, screen_ref)
        result = await self.invoke_action(tab_id, screen_id, label, "visible", container, record_ref, expect,
                                          role=role, screen_ref=screen_ref, row_target=row_target)
        return {**result, "path": "fallback"}

    async def dismiss_popup(self, tab_id, screen_id, popup_ref, record_ref, screen_ref, *, locked=False):
        tab = self.tab(tab_id)
        async with nullcontext() if locked else tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base)
            self.require_ready(before, allow_dialog=True)
            self.check_command(tab_id, "cancel", "dialog", tab=tab)
            if before["screen_id"] != screen_id or before["record_ref"] != record_ref:
                raise OperationError("record_context_changed", "Inspect the current screen before dismissing its popup.")
            if screen_ref is not None:
                self.guard_reference(tab, base, before, screen_ref, for_write=True, argument="screen_ref")
            elif record_ref is None:
                raise OperationError("action_scope_required", "Supply the observed shared screen reference.")
            popup = next((item for item in before.get("overlays", []) if item["ref"] == popup_ref), None)
            if not popup or not popup.get("dismissible"):
                raise OperationError("popup_unavailable", "Inspect the current popup and use its observed reference.")
            if popup.get("dialog") and self.observe_dialog_reply(tab, before):
                raise OperationError("dialog_reply_pending", "Observe the previous reply or explicitly abandon the dialog.",
                                     "unknown")

            async def observe():
                return await self.read(tab, base, "dismiss_popup", screen=screen_id, expectedContext=before["context"],
                                       expectedKey=self.record_key(before), dialog_ref=before.get("dialog_ref"),
                                       popup_ref=popup_ref, dismiss_dialog=popup.get("dialog", False))

            target = await observe()
            self.require_ready(target, allow_dialog=True)
            if not target.get("popup"):
                return {"tab_id": tab_id, "state": "popup_closed", "path": "fallback"}
            try:
                if target.get("escape"):
                    await tab.key("Escape")
                else:
                    await tab.click(self.require_point(target, "popup opener", allow_dialog=True))
                _, closed = await self.wait(observe, lambda data: data["state"] == "ready" and
                                            data.get("popup") is False, seconds=0.8)
            except OperationError as error:
                if error.details["outcome"] == "not_applied" and not target.get("escape") and not target.get("point"):
                    raise
                closed = False
            return {"tab_id": tab_id, "state": "popup_closed" if closed else "popup_close_unconfirmed",
                    "path": "fallback", **({} if closed else {"outcome": "unknown"})}

    @staticmethod
    def observe_dialog_reply(tab, screen):
        reply = getattr(tab, "pending_dialog_reply", None)
        errors = screen.get("errors")
        if reply and screen["state"] == "ready" and (
                screen.get("dialog_ref") != reply["ref"] or (errors and errors != reply["errors"])):
            tab.pending_dialog_reply = reply = None
        return reply

    @classmethod
    def pending_client_work(cls, tab, screen, *, since=None):
        work = {}
        if screen.get("grid_editors"):
            work["visible_grid_editors"] = screen["grid_editors"]
        if tab.network:
            work["active_site_requests"] = len(tab.network)
        reply = cls.observe_dialog_reply(tab, screen)
        if reply:
            work["pending_dialog_command"] = reply["command"]
        action = cls.recent_action(tab, screen)
        if action:
            work["recent_command_dispatch"] = {"command": action["command"], "click": action["click"]}
        if since is not None and tab.network_epoch != since:
            work["site_requests_started"] = tab.network_epoch - since
        return work

    @staticmethod
    def recent_action(tab, screen):
        action = getattr(tab, "unconfirmed_action", None)
        if action and perf_counter() - action["sent_at"] < 5 and action["context"] == (
                screen.get("screen_id"), screen.get("context"), screen.get("record_ref"), tab.navigation_epoch):
            return action
        return None

    async def action_destination(self, tab, base):
        """The record the last command left this tab on, when it is not the record the command started from.
        A long operation (Reverse, a conversion) can end on a new record after the command has returned."""
        action = getattr(tab, "action_navigation", None)
        if not action or perf_counter() - action["started"] > 900:
            return {}

        def settled(data):
            return (data["state"] in TERMINAL or data.get("dialog") or data["state"] == "ready" and not data.get("busy")
                    and not data.get("record_settling") and not tab.network)

        # A completed operation can still be loading the record it ends on.
        try:
            current, ready = await self.wait(lambda: self.read(tab, base, "screen_state"), settled, seconds=2.5)
            if ready and current["state"] == "ready" and not current.get("dialog"):
                current = await self.snapshot(tab, base, {"kind": "fields", "limit": 1})
        except OperationError:
            return {}
        if (not ready or current["state"] != "ready" or current.get("busy") or current.get("record_settling")
                or current.get("dialog") or not current.get("screen_id")):
            return {}
        if (current["screen_id"] == action["screen"] and current.get("context") == action["context"]
                and self.record_key(current) == action["key"]):
            return {}
        return {"destination": {"tab_id": tab.id, "screen_id": current["screen_id"], "state": "ready",
                                "ref": current.get("ref"), "record_ref": current.get("record_ref")},
                "origin_key": action["key"]}

    async def action_navigation(self, tab, base, screen, *, check_source=False):
        action = getattr(tab, "action_navigation", None)
        if not action or action["epoch"] != tab.navigation_epoch or action["screen"] != screen or (
                perf_counter() - action["started"] > 120):
            return {}
        children = tab.browser.children_after(tab, action["sequence"])
        if not children and tab.window_requests == action["window_requests"]:
            return {}
        if check_source:
            try:
                async with asyncio.timeout(0.55):
                    source = await self.read(tab, base, "screen_state")
            except (OperationError, TimeoutError):
                return {}
            if source.get("screen_id") != screen or source.get("context") != action["context"] or (
                    self.record_key(source) != action["key"]):
                return {}
        opened = []
        for info in children[:6]:
            url = info.get("url") or info.get("pendingUrl") or ""
            if url not in {"", "about:blank"}:
                try:
                    if base_for(url, [base]) != base:
                        continue
                except ValueError:
                    continue
            child = tab.browser.tab(info["targetId"])
            child.opener_id = tab.target_id
            tab.browser.observe_opener(child.target_id, info)
            child.related_base = base
            item = {"tab_id": child.id, "state": "loading",
                    "tab_mode": "read_only" if self.profile == "read_only" or
                    child.target_id in tab.browser.read_only_targets else "write_enabled"}
            if len(children) == 1 and url not in {"", "about:blank"}:
                try:
                    async with asyncio.timeout(0.7):
                        async with child.lock:
                            site = await self.sites.probe(child, url)
                            if site and site["base_url"] == base:
                                item.update(screen_id=site.get("screen_id"), login_state=site["login_state"])
                                if site["login_state"] == "signed_in":
                                    found = await self.snapshot(child, base, {"kind": "fields", "limit": 1})
                                    if found["state"] == "ready" and not found.get("busy") and not found.get("record_settling"):
                                        item.update(state="ready", record_ref=found.get("record_ref"))
                except (OperationError, TimeoutError):
                    pass
            opened.append(item)
        if opened:
            return {"opened_tabs": opened, "navigation": "child_observed" if len(opened) == 1 else "children_ambiguous"}
        if tab.window_requests > action["window_requests"]:
            return {"navigation": "window_requested_unconfirmed"}
        return {}

    async def read_visible(self, tab_id, scope="screen", container=None):
        """Fallback: the rendered text and controls of the active dialog, the screen, or one container."""
        tab = self.tab(tab_id)
        async with tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base)
            self.require_ready(before, allow_dialog=True)
            if scope == "dialog" and not before.get("dialog"):
                raise OperationError("dialog_not_open", "No dialog is open on this screen.")
            if scope == "container" and not container:
                raise OperationError("invalid_arguments", "scope container needs a container name.")
            data = await self.read(tab, base, "visible", screen=before["screen_id"],
                                   container=container if scope == "container" else None)
            self.require_ready(data, allow_dialog=True)
            if not data.get("found"):
                raise OperationError("container_not_found", "No visible container has that id or name.")
            return {"tab_id": tab_id, "state": "visible_read", "screen_id": before["screen_id"],
                    "dialog": before.get("dialog"), "text": data["text"], "controls": data["controls"],
                    **({"overlays": data["overlays"]} if data.get("overlays") else {}),
                    "ref": before["ref"], "record_ref": before["record_ref"],
                    "truncated": data["truncated"], "coverage": "rendered_in_scope"}

    @staticmethod
    def require_row_proof(data):
        proof = data.get("row_proof") or {}
        if data.get("state") != "ready" or data.get("busy") or proof.get("state") != "verified":
            raise OperationError("grid_row_selection_unverified", "Verify the exact row and clear any other selection before Delete.",
                                 reason=proof.get("state", "row_unresolved"))

    async def activate_grid_row(self, tab, observe):
        target = await observe()
        self.require_ready(target, allow_dialog=True)
        proof = target.get("row_proof") or {}
        if proof.get("state") == "row_inactive" and proof.get("row_point"):
            async with focus_scope(tab, target, observe) as current:
                self.require_ready(current, allow_dialog=True)
                candidate = current.get("row_proof") or {}
                if (candidate.get("state") == "row_inactive" and candidate.get("row_point") and
                        candidate.get("row_id") == proof.get("row_id") and current.get("foreground") is not False and
                        not current.get("busy") and not tab.network):
                    await tab.click(candidate["row_point"])
            target, _ = await self.wait(observe, lambda result: not result.get("busy") and not tab.network and
                                        (result.get("row_proof") or {}).get("state") == "verified", seconds=1.2)
        self.require_row_proof(target or {})

    async def invoke_action(self, tab_id, screen_id, command, scope="form", container=None, record_ref=None,
                            expect=None, role=None, screen_ref=None, row_target=None):
        from .diagnostics import status_signature

        screen_id = screen_id.upper()
        self.check_command(tab_id, command, scope)
        if row_target is not None and scope not in {"grid", "visible"}:
            raise OperationError("invalid_arguments", "Use row_target with a grid Delete command.")
        if scope == "grid" and not (container or row_target):
            raise OperationError("action_scope_required", "Supply the grid container for a grid command.")
        tab = self.tab(tab_id)
        async with tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base, track_operation=True)
            self.require_ready(before, allow_dialog=scope in ("dialog", "visible"))
            if before["screen_id"] != screen_id:
                raise OperationError("screen_changed", "Inspect the current screen and supply its ScreenID.")
            if before.get("record_settling"):
                raise OperationError("record_settling", "Wait for the record identity before running a command.")
            blank_navigation = bool(before.get("blank_form") and scope in ("form", "visible") and
                                    command_token(command) in {"first", "previous", "next", "last"})
            if before.get("blank_form") and not blank_navigation:
                raise OperationError("record_settling", "Open a record or create a draft before running this command.")
            if scope == "dialog" and not before.get("dialog"):
                raise OperationError("dialog_not_open", "No dialog is open on this screen.")
            if before["record_ref"] and not record_ref:
                raise OperationError("action_scope_required", "Supply the observed record reference.")
            if before["record_ref"] != record_ref:
                raise OperationError("record_context_changed", "Inspect the intended screen and supply its current record reference.")
            if screen_ref is not None:
                self.guard_reference(tab, base, before, screen_ref, for_write=True, allow_blank=blank_navigation,
                                     argument="screen_ref")
            elif record_ref is None:
                raise OperationError("action_scope_required", "Supply the observed shared screen reference as screen_ref.")

            dialog = before.get("dialog")
            dialog_ref = before.get("dialog_ref")
            pending = self.observe_dialog_reply(tab, before)
            if pending:
                return {"tab_id": tab_id, "screen_id": screen_id, "command": command, "dialog": dialog,
                        "state": "dialog_reply_pending", "outcome": "unknown",
                        "pending_client_work": self.pending_client_work(tab, before),
                        "hint": "Observe the previous dialog command before sending further input."}
            async def read():
                return await self.read(tab, base, "command", screen=screen_id, expectedContext=before["context"],
                                       expectedKey=self.record_key(before), command=command, scope=scope,
                                       container=container, role=role, expectedDialog=dialog,
                                       expectedDialogId=before.get("dialog_id"), expectedDialogRef=dialog_ref,
                                       **({"row_target": row_target} if row_target else {}))

            if row_target:
                grid_ref = row_target["grid_ref"]
                if grid_ref.get("dialog_ref") != dialog_ref:
                    raise OperationError("stale_reference", "Inspect the active scope for the grid's current reference.")
                guard = self.guard_reference(tab, base, before, grid_ref, for_write=True, argument="row_target.grid_ref")
                self.require_write(tab_id, tab)

                async def observe_row():
                    return await self.read(tab, base, "grid_row_target", ref=grid_ref, row_target=row_target,
                                           expectedGridDialog=dialog_ref, **guard)

            choice = await read()
            self.require_ready(choice, allow_dialog=scope in ("dialog", "visible"))
            opened_by_call = None
            if choice.get("opener"):
                async with focus_scope(tab, choice, read) as choice:
                    self.require_ready(choice, allow_dialog=scope in ("dialog", "visible"))
                    if choice.get("opener"):
                        opened_by_call = choice.get("opener_ref")
                        await tab.click(choice["opener"])
                        choice, _ = await self.wait(read, lambda item: item.get("point") or item.get("menu_ready")
                                                     or item.get("dialog"), seconds=1)
            async def cleanup_menu(error, observed):
                refs = (observed or {}).get("menu_refs", [])
                popup = next((item["popup_ref"] for item in refs
                              if item["opener_ref"] == opened_by_call), None) if opened_by_call else None
                if popup:
                    try:
                        result = await self.dismiss_popup(tab_id, screen_id, popup, record_ref, screen_ref, locked=True)
                    except OperationError:
                        return error
                    return OperationError.from_details({**error.details, "popup_closed": result["state"] == "popup_closed"})
                return error

            for attempt in range(4):
                try:
                    self.require_point(choice or before, "scoped command", allow_dialog=scope in ("dialog", "visible"))
                    break
                except OperationError as error:
                    # A control can be covered for a moment while the screen rerenders.
                    if (error.details["code"] != "control_unavailable" or attempt == 3 or
                            error.details.get("availability") == "disabled"):
                        raise await cleanup_menu(error, choice)
                    await asyncio.sleep(0.4)
                    choice = await read()
            resolved = choice.get("action")
            if not resolved:
                raise OperationError("control_unavailable", "The resolved command has no rendered identity.")
            if blank_navigation and (resolved["scope"] != "form" or
                                     command_token(resolved["name"]) not in {"first", "previous", "next", "last"}):
                raise OperationError("action_scope_required", "Use a rendered form record-navigation command.")
            try:
                self.check_command(tab_id, resolved["name"], resolved["scope"], tab=tab, aliases=resolved["aliases"],
                                   clean_cancel=before.get("dirty") is False and not before.get("new_record")
                                   and not before.get("dialog") and not self.pending_client_work(tab, before))
            except OperationError as error:
                raise await cleanup_menu(error, choice)
            output = {"tab_id": tab_id, "screen_id": screen_id, "command": command}
            tokens = {command_token(name) for name in (resolved["name"], *resolved["aliases"])}
            grid_delete = resolved["scope"] == "grid" and bool(tokens & GRID_DELETE_COMMANDS)
            if grid_delete and "deleteall" in tokens:
                error = OperationError("grid_bulk_delete_unsupported", "Use single-row Delete with an exact row target.")
                raise await cleanup_menu(error, choice)
            if grid_delete and not row_target:
                error = OperationError("grid_row_target_required", "Supply row_target with the exact grid and row to delete.")
                raise await cleanup_menu(error, choice)
            if row_target and not grid_delete:
                error = OperationError("grid_row_selection_unverified", "The command no longer resolves to the target grid's Delete.")
                raise await cleanup_menu(error, choice)
            await tab.observe_network()
            if grid_delete:
                if (choice.get("row_proof") or {}).get("state") != "verified":
                    try:
                        await self.activate_grid_row(tab, observe_row)
                    except OperationError as error:
                        raise await cleanup_menu(error, choice)
                output.update(row_target=row_target, row_removal="verification_required")
            row_delete = getattr(tab, "pending_row_delete", None)
            delete_context = (screen_id, before["context"], before["record_ref"], tab.navigation_epoch)
            if row_delete and (row_delete["dialog_ref"] != dialog_ref or row_delete["context"] != delete_context):
                tab.pending_row_delete = row_delete = None
            if scope == "dialog" and row_delete:
                output.update(row_target=row_delete["target"], row_removal="verification_required")
            close_expected = bool(dialog and choice.get("dialog_result") in {"ok", "cancel", "yes", "no", "close"})
            network_epoch = getattr(tab, "network_epoch", None)
            completed_before = getattr(tab, "network_completed", 0)
            failed_before = getattr(tab, "network_failed", 0)
            error_before = getattr(tab, "client_error_epoch", 0)
            wanted = None
            if expect:
                wanted = (expect["field"], self.expected_value(expect["value"]))
            prior_field = self.find_field(before, wanted[0]) if wanted else None
            can_confirm = prior_field is not None and not self.field_matches(prior_field, wanted[1])
            baseline = before.get("operation") or (await self.action_operation(tab, base, screen_id) if wanted else None)
            previous_operations = status_signature(before["operation"])[2] if before.get("operation") else []
            epoch_before = tab.navigation_epoch
            operation_result = None
            if hasattr(tab.browser, "target_sequence"):
                tab.action_navigation = {"epoch": tab.navigation_epoch, "screen": screen_id, "started": perf_counter(),
                                         "sequence": tab.browser.target_sequence, "window_requests": tab.window_requests,
                                         "context": before["context"], "key": self.record_key(before)}

            def same_record(item):
                return (item.get("screen_id") == screen_id and item.get("context") == before["context"]
                        and self.record_key(item) == self.record_key(before)
                        and (item.get("ref") or {}).get("draft_id") == (before.get("ref") or {}).get("draft_id"))

            def expectation_met(item):
                if not can_confirm or not same_record(item) or item.get("dialog") or item.get("busy") or tab.network:
                    return False
                observed = self.find_field(item, wanted[0])
                return (observed is not None and field_key(observed) == field_key(prior_field)
                        and self.field_matches(observed, wanted[1]))

            def dialog_changed(item):
                return item.get("dialog_ref") != dialog_ref or item.get("dialog") != dialog

            def transition(item):
                nonlocal operation_result
                operation = item.get("operation")
                if operation and item["state"] == "ready" and not item.get("dialog") and same_record(item) and (
                        tab.navigation_epoch == epoch_before):
                    remaining = previous_operations.copy()
                    new_statuses = set()
                    for entry in status_signature(operation)[2]:
                        if entry in remaining:
                            remaining.remove(entry)
                        else:
                            new_statuses.add(entry["status"])
                    for status in ("failed", "in_progress", "completed_with_warning", "completed"):
                        if status in new_statuses:
                            operation_result = (status, operation)
                            return True
                if close_expected:
                    return item["state"] == "ready" and (
                        dialog_changed(item) or bool(item.get("errors") and item["errors"] != before["errors"])
                        or item.get("screen_id") != screen_id or item.get("context") != before["context"])
                if wanted and can_confirm:
                    return item["state"] == "ready" and (
                        not same_record(item) or dialog_changed(item) or
                        item.get("errors") != before["errors"] or expectation_met(item)
                        or item.get("processing_visible") and not before.get("processing_visible"))
                navigation = getattr(tab, "action_navigation", None)
                if navigation and (tab.window_requests > navigation["window_requests"] or
                                   tab.browser.children_after(tab, navigation["sequence"])):
                    return True
                return bool(dialog_changed(item) or item.get("errors") != before["errors"] or
                            item.get("screen_id") != screen_id or item.get("record_ref") != before["record_ref"] or
                            changed_fields(before, item) or grid_changes(before, item) or
                            item.get("save_enabled") != before["save_enabled"])

            def dialog_outcome(state, after):
                work = self.pending_client_work(tab, after or before, since=network_epoch)
                return {**output, "state": state, "outcome": "unknown", "dialog": (after or before).get("dialog"),
                        **({"pending_client_work": work} if work else {}),
                        "hint": "Observe the dialog and verify the command result before sending further input."}

            def dispatch_evidence(click):
                epoch = getattr(tab, "network_epoch", None)
                started = epoch - network_epoch if epoch is not None and network_epoch is not None else None
                errors = [item["kind"] for item in getattr(tab, "client_errors", ()) if item["sequence"] > error_before]
                completed = getattr(tab, "network_completed", 0) - completed_before
                failed = getattr(tab, "network_failed", 0) - failed_before
                return {"click": click, "site_requests_started": started, "active_site_requests": len(tab.network),
                        **({"site_requests_completed": completed} if completed else {}),
                        **({"site_requests_failed": failed} if failed else {}),
                        **({"client_errors": errors} if errors else {})}

            def unconfirmed(state, after):
                tab.unconfirmed_action = {"command": resolved["name"], "click": click, "sent_at": perf_counter(),
                                          "context": (screen_id, before["context"], before["record_ref"], tab.navigation_epoch)}
                work = self.pending_client_work(tab, after or before, since=network_epoch)
                return {**output, "state": state, "outcome": "unknown", "pending_client_work": work,
                        **({"screen": compact(after)} if after and after.get("dialog") else {}),
                        "hint": "Verify the expected field, grid, or dialog before another command."}

            click = "unconfirmed"
            attempted = False
            current = choice
            try:
                async with focus_scope(tab, choice, read) as current:
                    if grid_delete:
                        current = await read()
                        self.require_row_proof(current)
                        if tab.network:
                            raise OperationError("busy", "Wait for the selected grid row to settle before Delete.")
                    if current.get("action") != resolved or current.get("foreground") is False:
                        raise OperationError("action_focus_unconfirmed", "Verify the same command in the active scope.")
                    if current.get("processing_close") and current.get("processing_active"):
                        raise OperationError("busy", "Wait for the processing dialog to complete before closing it.",
                                             processing=True)
                    point = self.require_point(current, "scoped command", allow_dialog=scope in ("dialog", "visible"))
                    if close_expected and dialog_ref:
                        tab.pending_dialog_reply = {"ref": dialog_ref, "command": resolved["name"], "errors": before["errors"]}
                    attempted = True
                    await tab.click(point)
                click = "sent"
                after, observed = await self.wait(lambda: self.snapshot(tab, base, track_operation=True), transition,
                                                  seconds=10 if wanted else 8 if dialog else 2.5)
            except OperationError as error:
                if not attempted:
                    raise await cleanup_menu(error, current)
                output["dispatch"] = dispatch_evidence(click)
                output.update(await self.action_navigation(tab, base, screen_id))
                if dialog:
                    return dialog_outcome("dialog_action_unconfirmed", None)
                return unconfirmed("action_unconfirmed", None)
            output["dispatch"] = dispatch_evidence(click)
            output.update(await self.action_navigation(tab, base, screen_id))
            if after:
                self.observe_dialog_reply(tab, after)
                if after.get("screen_id") and not same_record(after) and not after.get("dialog"):
                    destination = {"tab_id": tab.id, "screen_id": after["screen_id"], "state": "settling"}
                    if (after["state"] == "ready" and after.get("ref") and not after.get("busy") and not tab.network
                            and not after.get("record_settling")):
                        destination.update(state="ready", ref=after["ref"], record_ref=after.get("record_ref"))
                    output["destination"] = destination
                if grid_delete and same_record(after) and after.get("dialog_ref") and dialog_changed(after):
                    tab.pending_row_delete = {"target": row_target, "dialog_ref": after["dialog_ref"], "context": delete_context}
                elif row_delete and dialog_changed(after):
                    tab.pending_row_delete = None
                target = output.get("row_target")
                if (target and target.get("key") and not target["grid_ref"].get("dialog_ref") and
                        after["state"] == "ready" and same_record(after) and
                        not after.get("dialog") and not after.get("busy") and not tab.network):
                    try:
                        current_row = await self.read(tab, base, "grid_row_target", ref=target["grid_ref"],
                                                      row_target=target, expectedGridDialog=None, screen=screen_id,
                                                      expectedContext=before["context"], expectedKey=self.record_key(before))
                    except OperationError:
                        current_row = {}
                    if (current_row.get("state") == "ready" and not current_row.get("busy") and not tab.network and
                            current_row.get("row_proof") == {"state": "row_unresolved", "matches": 0}):
                        output["row_removal"] = "absent_in_current_grid"
            if after and after["state"] in TERMINAL:
                return {**output, "state": after["state"], "outcome": "unknown", "screen": compact(after)}
            if operation_result:
                status, operation = operation_result
                tab.unconfirmed_action = None
                result = {**output, "state": "operation_" + status, "outcome": "unknown",
                          "operation": {**operation, "correlation": "visible_after_dispatch"}}
                if status == "in_progress":
                    result["hint"] = "Call get_operation_status on this tab with after=operation.observation_id."
                return result
            processing = (wanted and after and after.get("processing_visible") and not before.get("processing_visible")
                          and not expectation_met(after))
            if not observed or not after or processing:
                if wanted and after and same_record(after) and (actual := self.find_field(after, wanted[0])):
                    output["observed_value"] = actual["value"]
                if wanted and (operation := await self.action_operation(tab, base, screen_id)):
                    if operation["observations"] and (not baseline or operation["observation_id"] != baseline["observation_id"]):
                        output["operation"] = {**operation, "correlation": "visible_after_dispatch"}
                if dialog:
                    same_dialog = after and not dialog_changed(after)
                    state = "dialog_still_open" if close_expected and same_dialog else "dialog_action_unconfirmed"
                    return dialog_outcome(state, after)
                return unconfirmed("expectation_not_observed" if wanted else "action_dispatched", after)
            tab.unconfirmed_action = None
            validation = {name: after[name] for name in ("errors", "warnings", "validation_coverage", "validation_truncated")
                          if name in after} if after.get("errors") and after["errors"] != before["errors"] else {}
            if validation and not (dialog and dialog_changed(after)):
                return {**output, "state": "validation_failed", **validation}
            confirmed = expectation_met(after)
            grids = grid_changes(before, after)
            added = [index for grid in grids for index in grid.get("added_indexes", [])]
            if (grids and resolved["scope"] == "grid" and tokens & (GRID_DELETE_COMMANDS | {"insert"}) and
                    same_record(after) and after.get("dirty") is not False and after.get("record_ref")):
                tab.observed_dirty = after["record_ref"]
            return {**output, "state": "confirmed" if confirmed else "observed_transition",
                    **({} if confirmed else {"outcome": "unknown"}),
                    "observed_screen_id": after.get("screen_id"), "dialog": after.get("dialog"),
                    "dialog_detail": after.get("dialog_detail"),
                    **({"resulting_scope_validation": validation} if validation else {}),
                    "changed_fields": changed_fields(before, after)[:12],
                    **({"grid_changed": grids[:6]} if grids else {}),
                    **({"new_row_index": added[0]} if len(added) == 1 else {})}

    @staticmethod
    async def action_operation(tab, base, screen):
        if not getattr(tab.browser, "cdp", None):
            return None
        from .diagnostics import describe_operation, sample_operation

        try:
            async with asyncio.timeout(0.55):
                result = await sample_operation(tab, base, origin_for(parse_url(base)))
        except (OperationError, TimeoutError):
            return None
        if result and result.get("screen_id") == screen:
            return describe_operation(result, tab.navigation_epoch)
        return None

    @staticmethod
    def grid_rows(data, condition):
        """Row count of the grid the condition names, by grid name, id, or container."""
        wanted = (condition.get("name") or condition.get("container") or "").casefold()
        grids = [grid for grid in data.get("grid_state") or []
                 if not wanted or wanted in {str(grid[part]).casefold() for part in ("name", "id", "container")}]
        return grids[0]["rows"] if len(grids) == 1 and grids[0].get("loaded", True) else None

    async def wait_for(self, tab_id, condition, timeout_ms=5000):
        """Wait for a screen state: a field value, a dialog opening or closing, a grid row count, or no busy marker."""
        kind = condition["kind"]
        tab = self.tab(tab_id)
        async with tab.lock:
            if kind == "field_value" and ("field" not in condition or "value" not in condition):
                raise OperationError("invalid_arguments", "field_value needs field and value.")
            if kind == "grid_rows" and not ({"at_least", "equals"} & condition.keys()):
                raise OperationError("invalid_arguments", "grid_rows needs at_least or equals.")
            field_name = condition.get("field", "")
            value = self.expected_value(condition.get("value"))

            def rows_met(data):
                rows = self.grid_rows(data, condition)
                return rows is not None and (rows == condition["equals"] if "equals" in condition
                                             else rows >= condition["at_least"])

            def met(data):
                if data["state"] != "ready":
                    return False
                if kind == "field_value":
                    return not data.get("busy") and not tab.network and self.has_value(data, field_name, value)
                if kind == "dialog_open":
                    return bool(data.get("dialog"))
                if kind == "dialog_closed":
                    return not data.get("dialog") and not data.get("busy")
                if kind == "grid_rows":
                    return rows_met(data) and not data.get("busy")
                return (not data.get("busy") and not data.get("processing_active", data.get("processing_visible"))
                        and not tab.network
                        and not data.get("record_settling") and not data.get("grid_editors")
                        and not self.observe_dialog_reply(tab, data))

            base = None
            network_observed = False
            last_error = None

            async def sample():
                nonlocal base, network_observed, last_error
                try:
                    if base is None:
                        base = await self.current_base(tab)
                    if not network_observed:
                        await tab.observe_network()
                        network_observed = True
                    data = await self.snapshot(tab, base)
                except OperationError as error:
                    last_error = error.details["code"]
                    if last_error == "site_unconfirmed":
                        return {"state": "screen_loading"}
                    raise
                last_error = None
                return data

            start = perf_counter()
            result, observed = await self.wait(sample, met, seconds=timeout_ms / 1000)
            result = result or {"state": "screen_loading"}
            output = {"tab_id": tab.id, "state": "met" if observed and met(result) else "not_met",
                      "condition": kind, "waited_ms": round((perf_counter() - start) * 1000),
                      "screen": compact(result)}
            if last_error:
                output["observation_error"] = last_error
            if result["state"] in TERMINAL:
                output["state"] = result["state"]
            if kind == "grid_rows":
                output["rows"] = self.grid_rows(result, condition)
            if kind == "field_value":
                observed_field = self.find_field(result, field_name)
                output["observed_value"] = observed_field["value"] if observed_field else None
            return output

    @staticmethod
    def expected_value(value):
        if value is None:
            return ""
        return value if isinstance(value, bool) else str(value).strip().casefold()

    @staticmethod
    def find_field(data, name):
        wanted = name.strip().casefold()
        fields = data.get("fields", [])
        if "." in wanted:
            matches = [item for item in fields if wanted in
                       {item["name"].casefold(), (item["view"] + "." + item["name"]).casefold()}]
        else:
            matches = [item for item in fields if item["name"].rsplit(".", 1)[-1].casefold() == wanted]
        return matches[0] if len(matches) == 1 else None

    def has_value(self, data, name, value):
        field = self.find_field(data, name)
        return field is not None and self.field_matches(field, value)

    def field_matches(self, field, value):
        return (self.expected_value(field["value"]) == value or
                self.expected_value(field_value(field)) == value or
                equivalent(field["value"], value, field.get("editor_kind")))

    async def select_tab(self, tab_id, screen_id, tab_name, container=None, *, locked=False, record_ref=None):
        screen_id = screen_id.upper()
        tab = self.tab(tab_id)
        async with nullcontext() if locked else tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base, {"kind": "tabs", "limit": 1})
            self.require_ready(before)
            if before["screen_id"] != screen_id:
                raise OperationError("screen_changed", "Inspect the expected screen before selecting its tab.")
            if record_ref is not None and before["record_ref"] != record_ref:
                raise OperationError("record_context_changed", "The record changed before its tab could be selected.")

            async def observe():
                return await self.read(tab, base, "screen_tab", screen=before["screen_id"],
                                       expectedKey=self.record_key(before), expectedContext=before["context"],
                                       name=tab_name, container=container)

            def available(data):
                return (data.get("selected") or data.get("ambiguous") or data.get("point") or
                        data.get("overflow_point") or data.get("dialog") or data["state"] != "ready")

            target = await observe()
            self.require_ready(target)
            if target.get("selected"):
                return {"tab_id": tab_id, "screen_id": screen_id, "state": "unchanged",
                        "screen_tab": target["screen_tab"]}
            async with focus_scope(tab, target, observe) as target:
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
                            "state": "tab_selection_unconfirmed", "outcome": "unknown",
                            **{key: target[key] for key in ("layout", "candidates", "obstruction") if key in target}}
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
                    "state": "tab_selection_unconfirmed", "outcome": "unknown",
                    **{key: (observed or target)[key] for key in ("layout", "candidates", "obstruction")
                       if key in (observed or target)}}

    @staticmethod
    def key_matches(observed, requested):
        """The observed record key shows every requested part. A part without a view names the key field in any
        view; the observed key can have more parts, which the screen filled in."""
        if not observed or not requested:
            return observed == requested
        for name, value in requested.items():
            found = [item for field, item in observed.items() if field == name or "." not in name and
                     field.rsplit(".", 1)[-1].casefold() == name.casefold()]
            if len(found) != 1 or found[0] != value:
                return False
        return True

    @staticmethod
    def dirty(tab, snapshot):
        return snapshot.get("dirty") is True or (snapshot.get("dirty") is not False and
                                                tab.observed_dirty == snapshot.get("record_ref") and
                                                tab.observed_dirty is not None)

    async def open_screen(self, tab_id, screen_id, refresh=False, detail="summary", discard_changes=False, record_ref=None,
                          abandon_dialog_ref=None, screen_ref=None, key=None):
        if key is not None and (refresh or discard_changes or record_ref is not None):
            raise OperationError("invalid_arguments", "Supply key alone to open a record; refresh it afterwards with "
                                 "its record_ref.")
        if key is not None and (len({name.rsplit(".", 1)[-1].casefold() for name in key}) != len(key)
                                or "<NEW>" in key.values()):
            raise OperationError("invalid_arguments", "Use the record key names from record_ref.key with existing "
                                 "values. Use new_record for a new record.")
        if discard_changes and (not refresh or (record_ref is None) == (screen_ref is None)):
            raise OperationError("invalid_arguments", "Discard requires refresh=true and the current record_ref, or "
                                 "the shared screen_ref on a screen without a record.")
        if record_ref is not None and not refresh:
            raise OperationError("invalid_arguments", "Supply record_ref only with refresh.")
        if screen_ref is not None and not discard_changes:
            raise OperationError("invalid_arguments", "Supply screen_ref only to discard changes.")
        if abandon_dialog_ref and not discard_changes:
            raise OperationError("invalid_arguments", "Abandoning a dialog requires an explicitly authorized discard.")
        return self.present(await self.navigate(tab_id, screen_id, refresh,
                                                discard_ref=record_ref if discard_changes else None,
                                                discard_screen=screen_ref, record_key=key,
                                                refresh_ref=record_ref, abandon_dialog_ref=abandon_dialog_ref), detail)

    async def navigate(self, tab_id, screen_id, refresh, *, discard_ref=None, refresh_ref=None,
                       abandon_dialog_ref=None, locked=False, discard_screen=None, record_key=None):
        tab = self.tab(tab_id)
        requested = screen_id.upper()
        # Changes are discarded either on a verified record or, on a screen without a record, on its shared reference.
        discarding = discard_ref is not None or discard_screen is not None
        async with nullcontext() if locked else tab.lock:
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base)
            recovered_prompt = False
            if discarding and before["state"] == "unsaved_changes" and tab.dialog == "beforeunload":
                self.require_write(tab_id, tab)
                self.check_command(tab_id, "cancel", tab=tab)
                origin = discard_ref or discard_screen
                verified = (discard_ref == self.recovery_record(tab) if discard_ref is not None else
                            self.recovery_record(tab) is None and same_screen_ref(discard_screen, self.recovery_screen(tab)))
                if requested != origin["screen_id"] or not verified or abandon_dialog_ref is not None:
                    raise OperationError("record_context_changed", "Use the verified originating record to recover the native prompt.")
                # The pending browser navigation may have a different destination. Stay on its origin first.
                sequence = tab.dialog_sequence
                await tab.command("Page.handleJavaScriptDialog", {"accept": False})
                try:
                    async with asyncio.timeout(1.5):
                        while tab.dialog == "beforeunload" and tab.dialog_sequence == sequence:
                            await tab.lifecycle.wait()
                except TimeoutError:
                    return before
                recovered_prompt = not tab.dialog
                before = await self.snapshot(tab, base)
            if before["state"] in TERMINAL:
                return before
            same_screen = before["screen_id"] == requested or (
                before["state"] == "screen_loading" and (tab.site or {}).get("screen_id") == requested)
            if refresh_ref is not None and (not same_screen or before["record_ref"] != refresh_ref):
                raise OperationError("record_context_changed", "Refresh requires the reference to the current record. "
                                     "To navigate to another screen, omit refresh and record_ref.")
            if abandon_dialog_ref and (not before.get("dialog") or before.get("dialog_ref") != abandon_dialog_ref):
                raise OperationError("record_context_changed", "Inspect the current dialog before abandoning it.")
            abandoned_work = None
            if discarding:
                self.require_write(tab_id, tab)
                self.check_command(tab_id, "cancel", tab=tab)
                if not same_screen or before["record_ref"] != discard_ref:
                    raise OperationError("record_context_changed", "Inspect the record whose changes will be discarded.")
                if discard_screen is not None:
                    self.guard_reference(tab, base, before, discard_screen, for_write=True, allow_blank=True,
                                         argument="screen_ref")
                abandoned_work = self.pending_client_work(tab, before)
                remote_work = set(abandoned_work) - {"visible_grid_editors"}
                if recovered_prompt:
                    # The pending browser navigation was declined. Its dispatch evidence remains relevant to the caller.
                    remote_work.discard("recent_command_dispatch")
                processing = before.get("processing_active", before.get("processing_visible", False))
                if processing or (not abandon_dialog_ref and (before.get("busy") or remote_work)):
                    raise OperationError("busy", "Verify pending work before discarding the record.",
                                         busy=bool(before.get("busy")), processing=processing,
                                         pending_client_work=abandoned_work)
            if (same_screen and not refresh and before["state"] == "ready" and not before["busy"]
                    and not before.get("record_settling")
                    and (record_key is None or self.key_matches(self.record_key(before), record_key))):
                return before
            if self.dirty(tab, before) and not discarding:
                return {**before, "state": "unsaved_changes"}
            if refresh_ref is not None and not discarding and (
                    before.get("busy") or before.get("processing_active", before.get("processing_visible"))
                    or self.pending_client_work(tab, before)):
                raise OperationError("busy", "Wait for the record to settle before refreshing it.")
            if before["state"] != "screen_loading":
                self.require_ready(before, allow_dialog=bool(abandon_dialog_ref))
            epoch = tab.navigation_epoch
            reloading = same_screen and refresh
            accepted_discard = False
            expected_key = self.record_key(before) if reloading and not (discarding or before.get("new_record") or tab.draft) else None
            if record_key is not None:
                expected_key = record_key
            await tab.observe_network()
            # The agent's own navigation ends the scope of the previous command's destination.
            tab.action_navigation = None
            if reloading:
                try:
                    if discarding:
                        accepted_discard = await self.reload_discard(tab, epoch)
                    else:
                        await tab.command("Page.reload")
                except OperationError as error:
                    if not tab.dialog and error.details["code"] != "chrome_timeout":
                        raise
                tab.world = None
            elif not same_screen or record_key is not None:
                # Acumatica routes a record by its key fields in the screen URL (field names without the view).
                link = {} if record_key is not None else await self.read(tab, base, "screen_link", destination=requested)
                route = {"ScreenId": requested, **{name.rsplit(".", 1)[-1]: value
                                                   for name, value in (record_key or {}).items()}}
                if link.get("point"):
                    await tab.click(link["point"])
                else:
                    try:
                        outcome = await tab.command("Page.navigate", {"url": urljoin(base, "Main") + "?" +
                                                                     urlencode(route)})
                    except OperationError as error:
                        if not tab.dialog and error.details["code"] != "chrome_timeout":
                            raise
                    else:
                        if outcome.get("errorText") and not tab.dialog:
                            raise OperationError("navigation_failed", "Chrome could not open the requested screen.")
            def arrived(data):
                if data.get("screen_id") != requested or data["state"] != "ready" or (
                        reloading and tab.navigation_epoch == epoch):
                    return False
                if discarding and data.get("context") != before["context"]:
                    return False
                if data.get("dialog"):
                    return not discarding
                return (not data["busy"] and not tab.network and (self.record_ready(data) or data.get("blank_candidate"))
                        and (not expected_key or (self.key_matches(self.record_key(data), expected_key) and
                                                  data.get("context") == before["context"])))

            previous = None
            elsewhere = None

            def settled_elsewhere(data):
                """The requested screen settled on another record (Acumatica shows <NEW> or the last record when
                the routed key does not exist). Require the same record for a while before concluding."""
                nonlocal elsewhere
                if (record_key is None or tab.navigation_epoch == epoch or data.get("screen_id") != requested
                        or data["state"] != "ready" or data.get("busy") or tab.network or data.get("dialog")
                        or not self.record_ready(data) or self.key_matches(self.record_key(data), record_key)):
                    elsewhere = None
                    return False
                signature = (self.record_key(data), data.get("field_count"))
                if elsewhere is None or elsewhere[0] != signature:
                    elsewhere = (signature, perf_counter())
                    return False
                return perf_counter() - elsewhere[1] >= 1.0

            def stable_arrival(data):
                nonlocal previous
                signature = (self.record_key(data), data.get("field_count"), data.get("context")) if arrived(data) else None
                stable = signature is not None and signature == previous
                previous = signature
                return stable or settled_elsewhere(data)

            async def observe_arrival():
                nonlocal accepted_discard
                if discarding and tab.dialog == "beforeunload":
                    if not accepted_discard and tab.navigation_epoch == epoch:
                        await tab.command("Page.handleJavaScriptDialog", {"accept": True})
                        accepted_discard = True
                    if accepted_discard:
                        return {"state": "screen_loading"}
                return await self.read(tab, base, "screen_state")

            _, completed = await self.wait(observe_arrival, stable_arrival, seconds=NAVIGATION_SECONDS,
                                           phase="navigation_ready_ms")
            result = await self.snapshot(tab, base)
            if not completed and arrived(result):
                # The full snapshot may be the first conclusive state after a cold transition.
                stable_arrival(result)
                _, completed = await self.wait(observe_arrival, stable_arrival, seconds=0.25)
                if completed:
                    result = await self.snapshot(tab, base)
            if completed and arrived(result):
                if discarding:
                    result = {**result, "discarded_changes": True}
                    if recovered_prompt:
                        result.update(recovered_prompt="beforeunload", previous_outcome="unknown")
                if abandon_dialog_ref:
                    result.update(abandoned_dialog_ref=abandon_dialog_ref,
                                  pending_reply_abandoned=bool((abandoned_work or {}).get("pending_dialog_command")),
                                  previous_outcome="unknown")
                return result
            if result["state"] in TERMINAL:
                return result
            if completed and record_key is not None and result.get("screen_id") == requested:
                return {**result, "state": "record_not_found", "requested_key": record_key,
                        "hint": "The screen opened without the requested record. Check the key values."}
            return {**result, "state": "navigation_unconfirmed", "requested_screen_id": requested,
                    **({"requested_key": expected_key} if expected_key else {})}

    @staticmethod
    async def reload_discard(tab, epoch):
        lifecycle = tab.lifecycle
        reload = asyncio.create_task(tab.command("Page.reload"))
        changed = asyncio.create_task(lifecycle.wait())
        accepted = False
        try:
            await asyncio.wait((reload, changed), return_when=asyncio.FIRST_COMPLETED)
            if tab.dialog == "beforeunload" and tab.navigation_epoch == epoch:
                await tab.command("Page.handleJavaScriptDialog", {"accept": True})
                accepted = True
            await reload
            return accepted
        finally:
            for task in (reload, changed):
                task.cancel()
            await asyncio.gather(reload, changed, return_exceptions=True)

    async def adopt_draft(self, tab, base, snapshot):
        if not tab.draft:
            tab.draft = {"id": uuid4().hex, "base": base, "screen": snapshot["screen_id"],
                         "context": snapshot["context"], "key": self.record_key(snapshot), "key_pending": False}
        return {**await self.snapshot(tab, base), "state": "new_record"}

    async def new_record(self, tab_id):
        self.require_write(tab_id)
        return self.present(await self.insert_record(tab_id))

    async def insert_record(self, tab_id):
        tab = self.tab(tab_id)
        async with tab.lock:
            self.require_write(tab_id, tab)
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base)
            self.require_ready(before)
            if before.get("record_settling") and not before.get("blank_key_editors"):
                return {**before, "state": "record_settling"}
            if self.dirty(tab, before):
                return {**before, "state": "unsaved_changes"}
            if before["new_record"] or (tab.draft and before["record_ref"]):
                return {**await self.adopt_draft(tab, base, before), "draft_reused": True}
            if tab.draft:
                raise OperationError("draft_context_unconfirmed", "Wait for the current draft to become visible.")
            async def insert_control():
                return await self.read(tab, base, "insert", screen=before["screen_id"],
                                       expectedContext=before["context"], expectedKey=self.record_key(before),
                                       allowGrid=before["screen_kind"] == "grid")

            command = await insert_control()
            if command["state"] == "ready" and not command.get("point") and not command.get("candidates") and not before.get("busy"):
                return {**before, "state": "new_record_unavailable",
                        "hint": "The settled form has no rendered Insert or New action. Check the screen's Help."}
            self.require_point(command, "form Insert")
            action = command.get("action") or {"name": "Insert", "scope": "form", "aliases": []}
            self.check_command(tab_id, action["name"], action["scope"], tab=tab, aliases=action["aliases"])
            prior_tabs = {candidate.target_id for candidate, _ in await tab.browser.targets()}
            async with focus_scope(tab, command, insert_control) as current:
                if current.get("action") != command.get("action") or current.get("foreground") is False:
                    raise OperationError("action_focus_unconfirmed", "Inspect the form's Insert command again.")
                point = self.require_point(current, "form Insert")
                try:
                    await tab.click(point)
                except OperationError:
                    return {"tab_id": tab.id, "state": "new_record_unconfirmed", "outcome": "unknown"}

            deadline = asyncio.get_running_loop().time() + 8
            def has_draft(data):
                return data.get("new_record") or (
                    data.get("blank_key_editors") and not data.get("busy") and data.get("screen_id") == before["screen_id"]
                    and data.get("context") == before["context"]
                    and bool(self.record_key(before)))

            while asyncio.get_running_loop().time() < deadline:
                after, _ = await self.wait(lambda: self.snapshot(tab, base), has_draft, seconds=0.5)
                if after and after["state"] in TERMINAL:
                    return after
                if after and has_draft(after) and after["state"] == "ready":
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

    async def field_target(self, tab, base, before, field_ref, *, lookup=False, for_write=False, visible_editor=False,
                           text_check=None):
        self.require_ready(before)
        observed = self.field_entry(before, field_ref) or field_ref
        allow_blank = self.is_key_field(before, observed)
        guard = self.guard_reference(tab, base, before, field_ref, for_write=for_write, allow_blank=allow_blank,
                                     argument="field_ref")
        return await self.read(tab, base, "field", ref=field_ref, lookup=lookup, visible_editor=visible_editor,
                               text_check=text_check, **guard)

    async def guarded_text(self, tab, base, target, value, observe, *, allow_dialog=False, commit=False,
                           finish_key=None, modifiers=0, error_code="field_focus_unconfirmed"):
        masked = target.get("masked_date", False)
        if masked and not re.fullmatch(r"[0-9/.: +\-]{0,40}", value):
            raise OperationError("invalid_field_value", "Use the date or time format shown by the editor.")
        async def receipt(token, **options):
            return await self.read(tab, base, "text_guard_status", token=token, **options)

        return await enter_text(tab, target, value, observe, receipt, commit=commit, masked=masked,
                                finish_key=finish_key, modifiers=modifiers, error_code=error_code,
                                check_ready=lambda data: self.require_ready(data, allow_dialog=allow_dialog))

    def is_key_field(self, data, field):
        name = field["name"].casefold()
        names = {name, field["view"].casefold() + "." + name}
        return any(key.casefold() in names for key in self.key_fields(data))

    @staticmethod
    def field_entry(data, field_ref):
        candidates = [item for item in data.get("fields", []) if is_control(item, field_ref)]
        return candidates[0] if len(candidates) == 1 else None

    async def finish_edit(self, tab, base, before, ref, expected, *, key_edit=False, ignore_dialog=None,
                          visible_editor=False, watch_key=False, committed=True, record_load=False,
                          network_before=None, navigation_before=None):
        prior = None
        seen_dialog = None
        known = {ignore_dialog, (before.get("dialog"), before.get("dialog_id"))}

        def new_dialog(data):
            """A dialog that stays open across two samples and is not the selector or one that was already open."""
            nonlocal seen_dialog
            current = (data.get("dialog"), data.get("dialog_id")) if data.get("dialog") else None
            stable = bool(current) and current not in known and current == seen_dialog
            seen_dialog = current
            return stable

        def same_record(data):
            return (data.get("screen_id") == before.get("screen_id") and data.get("context") == before.get("context")
                    and (key_edit or record_load or data.get("record_ref") == before.get("record_ref")))

        def loaded_record(data, field):
            reference = data.get("record_ref")
            return (reference and not reference.get("draft_id") and not data.get("new_record")
                    and reference != before.get("record_ref") and self.record_key(data)
                    and (network_before is None or getattr(tab, "network_epoch", None) != network_before
                         or navigation_before is not None and tab.navigation_epoch != navigation_before
                         or field.get("selected_key") == expected))

        def unexpected_key(data):
            if not (watch_key and data["state"] == "ready" and not data.get("dialog") and
                    data.get("screen_id") == before.get("screen_id") and data.get("context") == before.get("context")):
                return False
            original, current = self.record_key(before), self.record_key(data)
            if original and current:
                return original != current
            if "record" in before and "record" in data:
                return False
            return any(self.is_key_field(before, field) for field in changed_fields(before, data))

        def accepted(data):
            nonlocal prior
            if unexpected_key(data):
                return True
            if data.get("errors") and data["errors"] != before.get("errors"):
                return True
            if new_dialog(data):
                return True
            field = self.field_entry(data, ref)
            if (not committed or not field or field.get("value_truncated") or data.get("dialog") or data["busy"] or tab.network
                    or not same_record(data)):
                prior = None
                return False
            if not (field_value(field) == expected or equivalent(field["value"], expected, field.get("editor_kind"))):
                return False
            if record_load and not loaded_record(data, field):
                return False
            signature = [field_value(item) for item in data["fields"]]
            stable = signature == prior
            prior = signature
            return stable

        async def sample():
            return await self.snapshot(tab, base, visible_editor=ref) if visible_editor else await self.snapshot(tab, base)

        result, settled = await self.wait(sample, accepted, seconds=7 if committed else 0.35)
        if result is None:
            raise OperationError("edit_unconfirmed", "The screen did not return after the input.", "unknown")
        if result["state"] in TERMINAL:
            return {**result, "outcome": "unknown"}
        changes = changed_fields(before, result)
        if unexpected_key(result):
            tab.observed_dirty = result.get("record_ref")
            return {"tab_id": tab.id, "state": "edit_misdirected", "outcome": "unknown", "changed_fields": changes,
                    "hint": "Verify the record identity and resolve its unsaved changes before editing or saving.",
                    **({"path": "fallback"} if visible_editor else {}), "screen": compact(result)}
        if settled and key_edit and tab.draft:
            tab.draft["key"] = self.record_key(result)
        if watch_key and before.get("record") == result.get("record") and before.get("record"):
            changes = [field for field in changes if not self.is_key_field(before, field)]
        if changes and same_record(result) and not record_load:
            tab.observed_dirty = result.get("record_ref")
        dialog_open = bool(result.get("dialog")) and seen_dialog is not None and seen_dialog not in known
        state = ("validation_failed" if result.get("errors") and result["errors"] != before.get("errors")
                 else "dialog_open" if dialog_open else "record_opened" if settled and record_load
                 else "updated" if settled else "record_navigation_unconfirmed" if record_load else "edit_unconfirmed")
        field = self.field_entry(result, ref)
        pending = (state == "edit_unconfirmed" and field is not None and same_record(result) and not record_load
                   and not key_edit and (committed or any(field_key(change) == field_key(field) for change in changes)))
        if field and (state == "updated" or pending):
            self.track_edit(tab, result.get("record_ref"), ("field", *field_key(field)),
                            {"field": ref, "value": expected, "fallback": visible_editor,
                              "editor": field.get("editor_kind"), "pending": pending,
                              "section_path": field.get("section_path", [])})
        grids = grid_changes(before, result)
        screen = compact(result)
        if record_load and state != "record_opened":
            screen = {key: value for key, value in screen.items() if key not in {"record", "ref", "record_ref"}}
        return {"tab_id": tab.id, "state": state, "changed_fields": changes,
                **({"grid_changed": grids[:6]} if grids else {}),
                **({"record_ref": result["record_ref"]} if state == "record_opened" else {}),
                **({"hint": "Input delivery or commit could not be verified. Inspect the same field before retrying."}
                   if not committed and state == "edit_unconfirmed" else {}),
                **({"outcome": "unknown"} if state in {"edit_unconfirmed", "record_navigation_unconfirmed"} else {}),
                **({"path": "fallback"} if visible_editor else {}),
                "validation": result.get("errors", []), "screen": screen}

    async def set_field(self, tab_id, field_ref, value, visible_editor=False):
        self.require_write(tab_id)
        if visible_editor and (field_ref["role"] != "textbox" or not field_ref["label"] or field_ref["name"]):
            raise OperationError("invalid_arguments", "Use the exact editor label and role textbox without a technical name.")
        tab = self.tab(tab_id)
        async with tab.lock:
            self.require_write(tab_id, tab)
            base = await self.current_base(tab)
            before = (await self.snapshot(tab, base, visible_editor=field_ref) if visible_editor
                      else await self.snapshot(tab, base))
            await tab.observe_network()
            target = await self.field_target(tab, base, before, field_ref, for_write=True, visible_editor=visible_editor)
            self.require_ready(target)
            if target.get("editor_kind") == "choice":
                if not isinstance(value, str):
                    raise OperationError("invalid_field_value", "Pass an exact rendered option caption or value.")
                return await self.select_field_choice(tab, base, before, field_ref, value, visible_editor=visible_editor)
            editor = target.get("editor", "").lower()
            rich_text = target.get("editor_kind") == "rich_text"
            identity_ref = target.get("identity", field_ref)
            key_target = self.is_key_field(before, identity_ref)
            key_edit = bool(tab.draft and key_target)
            if editor == "checkbox":
                if type(value) is not bool:
                    raise OperationError("invalid_field_value", "Pass a boolean for this checkbox.")
                if target["value"] == value:
                    return {"tab_id": tab.id, "state": "unchanged", "changed_fields": [], "screen": compact(before)}

                async def observe_checkbox():
                    return await self.field_target(tab, base, before, field_ref, for_write=True)

                async with focus_scope(tab, target, observe_checkbox) as current:
                    self.require_ready(current)
                    if (current.get("identity", field_ref) != identity_ref or current.get("editor") != "checkbox" or
                            type(current.get("value")) is not bool or current.get("foreground") is False):
                        raise OperationError("field_focus_unconfirmed", "The intended checkbox changed before input.")
                    if current["value"] == value:
                        return {"tab_id": tab.id, "state": "unchanged", "changed_fields": [], "screen": compact(before)}
                    point = self.require_point(current, "checkbox")
                    try:
                        await tab.click(point)
                    except OperationError as error:
                        raise OperationError.from_details({**error.details, "outcome": "unknown"}) from error
                expected = value
            elif rich_text or editor in ("text", "search", "number", "tel", "email", "url", "textarea", "div", "span"):
                self.require_point(target, "field")
                if rich_text and value is not None and not isinstance(value, str):
                    raise OperationError("invalid_field_value", "Pass plain text for the rich-text editor.")
                if type(value) is bool:
                    raise OperationError("invalid_field_value", "Pass a value accepted by the visible editor.")
                expected = "" if value is None else str(value).strip()
                if not target.get("value_truncated") and field_value(target) == expected:
                    return {"tab_id": tab.id, "state": "unchanged", "changed_fields": [], "screen": compact(before)}
                if key_edit:
                    tab.draft["key_pending"] = True

                async def observe(text_check=None):
                    return await self.field_target(tab, base, before, field_ref, for_write=True,
                                                   visible_editor=visible_editor, text_check=text_check)

                try:
                    text = "" if value is None else str(value)
                    network_before = getattr(tab, "network_epoch", None)
                    navigation_before = getattr(tab, "navigation_epoch", None)
                    committed = await self.guarded_text(tab, base, target, text, observe, commit=True)
                    return await self.finish_edit(tab, base, before, field_ref, expected, key_edit=key_edit,
                                                  visible_editor=visible_editor, watch_key=not key_target,
                                                  committed=committed, record_load=key_target and not key_edit,
                                                  network_before=network_before, navigation_before=navigation_before)
                except OperationError as error:
                    if error.details["code"] == "field_focus_unconfirmed":
                        raise
                    raise OperationError.from_details({**error.details, "outcome": "unknown"}) from error
                finally:
                    if key_edit and tab.draft:
                        tab.draft["key_pending"] = False
            else:
                self.require_point(target, "field")
                raise OperationError("unsupported_editor", "Use a supported editor or the field's lookup.",
                                     **self.control_evidence(base, "field_edit", editor))
            return await self.finish_edit(tab, base, before, field_ref, expected)

    async def choose_option(self, tab, observe, code, *, allow_dialog=False, commit=False):
        target = await observe()
        self.require_ready(target, allow_dialog=allow_dialog)
        if target.get("selected") and (not commit or not target.get("focused")):
            return target, True
        async with focus_scope(tab, target, observe) as target:
            self.require_ready(target, allow_dialog=allow_dialog)
            return await self.choose_observed_option(tab, target, observe, code, allow_dialog, commit)

    async def choose_observed_option(self, tab, target, observe, code, allow_dialog, commit):
        control = target.get("control_ref")
        opened = bool(target.get("opener") and not target.get("selected"))
        owns_popup = opened or bool(target.get("open"))
        dispatched = False
        candidates = target.get("candidates", [])
        try:
            if opened:
                await tab.click(target["opener"])
                target, _ = await self.wait(observe, lambda result: result.get("open") or result["state"] != "ready",
                                            seconds=2)
            target = target or {}
            candidates = target.get("candidates") or candidates
            if not target.get("selected"):
                def same_option(data):
                    return (bool(control) and data.get("control_ref") == control and data.get("anchors") == 1
                            and data.get("point") and (not data.get("native") or data["index"] <= 40))

                if not same_option(target):
                    raise OperationError(code, "Choose one enabled rendered option.", candidates=target.get("candidates", []))
                self.require_ready(target, allow_dialog=allow_dialog)
                display = target.get("display")
                if target.get("standard_option"):
                    await tab.hover(target["point"])
                    target, _ = await self.wait(
                        observe, lambda data: same_option(data) and data.get("display") == display and
                        data.get("highlighted") and data.get("popup_settled") is not False, seconds=0.35)
                    if not target or not same_option(target) or target.get("display") != display:
                        raise OperationError(code, "The rendered option changed before it could be selected.",
                                             candidates=candidates)
                    self.require_ready(target, allow_dialog=allow_dialog)

                def selection_matches(data):
                    return (data.get("control_ref") == control and data.get("selected") and
                            (not display or data.get("shown") == display))

                dispatched = True
                if target.get("native"):
                    async def focused_choice():
                        current = await observe()
                        return (current["state"] == "ready" and current.get("control_ref") == control
                                and current.get("foreground") is not False and current.get("focused"))

                    await tab.choose_native(target["point"], target["index"], focused_choice)
                else:
                    await tab.click(target["point"])
                target, verified = await self.wait(observe, selection_matches, seconds=1.5)
                if not verified:
                    raise OperationError(code, "The option was dispatched. Verify the current selection.", "unknown",
                                         candidates=candidates)
            if commit and target.get("focused") and target.get("control_ref") == control:
                response = await observe(control)
                if not response.get("committed"):
                    raise OperationError(code, "The control did not confirm the end of editing.", "unknown",
                                         candidates=candidates)
            if dispatched and (target.get("open") or commit):
                target, verified = await self.wait(
                    observe, lambda result: selection_matches(result) and not result.get("open"), seconds=1.5)
                if not verified:
                    raise OperationError(code, "The selected option did not settle.", "unknown", candidates=candidates)
            return target, False
        except OperationError as error:
            closed = False
            if owns_popup and control:
                try:
                    closed = await self.dismiss_choice(tab, observe, control)
                except OperationError:
                    pass
            details = {**error.details, **({"outcome": "unknown"} if dispatched else {}),
                       **({"popup_closed": closed} if owns_popup else {})}
            raise OperationError.from_details(details) from error

    async def dismiss_choice(self, tab, observe, control):
        def closed(data):
            return data.get("control_ref") == control and not data.get("open")

        active = await observe()
        if active.get("control_ref") != control:
            return False
        if not active.get("open"):
            return True
        if active.get("popup_settled") is False:
            active, _ = await self.wait(
                observe, lambda data: closed(data) or (data.get("control_ref") == control
                                                      and data.get("popup_settled") is not False), seconds=0.35)
            if not active or active.get("control_ref") != control:
                return False
            if closed(active):
                return True
        if active.get("popup_focused"):
            await tab.key("Escape")
            active, confirmed = await self.wait(observe, closed, seconds=0.35)
            if confirmed:
                return True
        if active and active.get("control_ref") == control and active.get("open") and active.get("dismiss"):
            await tab.click(active["dismiss"])
            _, confirmed = await self.wait(observe, closed, seconds=0.65)
            return confirmed
        return False

    async def select_field_choice(self, tab, base, before, ref, value, *, visible_editor=False):
        guard = self.guard_reference(tab, base, before, ref, for_write=True, argument="field_ref")

        async def choice(commit=None):
            return await self.read(tab, base, "field_choice", ref=ref, value=value,
                                   visible_editor=visible_editor, choice_commit=commit, **guard)

        target, unchanged = await self.choose_option(tab, choice, "field_option_unresolved", commit=True)
        if unchanged:
            return {"tab_id": tab.id, "state": "unchanged", "changed_fields": [], "screen": compact(before)}
        return await self.finish_edit(tab, base, before, ref, target["shown"], visible_editor=visible_editor)

    async def begin_lookup(self, tab, base, field_ref, key=None):
        before = await self.snapshot(tab, base)

        async def read():
            return await self.read(tab, base, "lookup", screen=field_ref["screen_id"], key=key,
                                   expectedKey=self.record_key(before), expectedContext=before["context"])

        if before.get("dialog") and tab.lookup and tab.lookup["ref"] == field_ref and tab.lookup["base"] == base:
            self.guard_reference(tab, base, before, field_ref, for_write=key is not None,
                                 allow_blank=self.is_key_field(tab.lookup["before"], field_ref), argument="field_ref")
            current = await read()
            if ((current.get("dialog"), current.get("dialog_id")) == tab.lookup["dialog"]
                    and current.get("dialog_ref") == tab.lookup.get("dialog_ref")):
                return tab.lookup["before"], current
        await tab.observe_network()
        async def opener():
            return await self.field_target(tab, base, before, field_ref, lookup=True, for_write=key is not None)

        async with focus_scope(tab, await opener(), opener) as target:
            await tab.click(self.require_point(target, "lookup button"))
        opened, confirmed = await self.wait(read, lambda data: data.get("lookup_present") and data.get("dialog"),
                                            seconds=4, phase="lookup_dialog_ms")
        if not confirmed:
            raise OperationError("lookup_unavailable", "The verified opener was clicked. The lookup dialog did not appear.",
                                 "unknown", availability="opening_unconfirmed")
        self.require_ready(opened, allow_dialog=True)
        tab.lookup = {"ref": field_ref, "base": base, "before": before,
                      "dialog": (opened.get("dialog"), opened.get("dialog_id")), "dialog_ref": opened.get("dialog_ref")}
        return before, opened

    async def lookup_rows(self, tab, base, opened, key=None):
        async def observe(text_check=None):
            result = await self.read(tab, base, "lookup", screen=opened["screen_id"], key=key,
                                     expectedKey=self.record_key(opened), expectedContext=opened["context"],
                                     text_check=text_check)
            self.require_ready(result, allow_dialog=True)
            if any(result.get(name) != opened.get(name) for name in ("dialog", "dialog_id", "dialog_ref")):
                raise OperationError("lookup_context_changed", "Inspect the active selector dialog.")
            return result

        empty_since = None

        def loaded(data):
            nonlocal empty_since
            state = data.get("rows_state")
            if tab.network or state != "empty":
                empty_since = None
                return state == "rendered" and not tab.network
            now = perf_counter()
            empty_since = empty_since if empty_since is not None else now
            return now - empty_since >= 0.35

        if loaded(opened):
            return opened, observe
        result, settled = await self.wait(observe, loaded, seconds=8, phase="lookup_rows_ms")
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
                    "rows_state": opened["rows_state"],
                    **{name: opened[name] for name in ("choices", "choices_truncated", "dialog_ref") if name in opened}}

    async def select_lookup(self, tab_id, field_ref, key):
        self.require_write(tab_id)
        tab = self.tab(tab_id)
        async with tab.lock:
            self.require_write(tab_id, tab)
            base = await self.current_base(tab)
            existing = tab.lookup
            try:
                return await self.select_lookup_key(tab, base, field_ref, key)
            except OperationError as error:
                lookup = tab.lookup
                if (error.details["outcome"] != "not_applied" or error.details["code"] not in
                        {"lookup_key_not_found", "lookup_key_unconfirmed", "ambiguous_lookup_key"} or
                        not lookup or lookup is existing or not lookup.get("dialog_ref")):
                    raise
                before = lookup["before"]
                try:
                    dismissed = await self.dismiss_popup(tab.id, before["screen_id"], lookup["dialog_ref"],
                                                         before["record_ref"], before["ref"], locked=True)
                except OperationError:
                    dismissed = {}
                closed = dismissed.get("state") == "popup_closed"
                if closed:
                    tab.lookup = None
                raise OperationError.from_details({**error.details, "popup_closed": closed}) from error

    async def select_lookup_key(self, tab, base, field_ref, key):
        before, opened = await self.begin_lookup(tab, base, field_ref, key)
        key_target = self.is_key_field(before, self.field_entry(before, field_ref) or field_ref)
        self.guard_reference(tab, base, before, field_ref, for_write=True, allow_blank=key_target, argument="field_ref")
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
            async def search(check=None):
                observed = await observe(check)
                return {**observed, **observed.get("search_target", {})}

            delivered = await self.guarded_text(tab, base, {**result, **result["search_target"]}, key, search,
                                                allow_dialog=True, finish_key="Enter",
                                                error_code="lookup_search_focus_unconfirmed")
            # A selector can move focus to its results as soon as the query is applied.
            if not delivered and (await observe()).get("search_value") != key:
                raise OperationError("lookup_key_unconfirmed", "Verify whether the selector search received the key.",
                                     "unknown")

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
        choice = result.get("choice")
        try:
            async with focus_scope(tab, result, observe) as result:
                if (result.get("matches") != 1 or result.get("foreground") is False or result.get("choice") != choice):
                    raise OperationError("lookup_key_unconfirmed", "Inspect the exact key in the active lookup.")
                point = self.require_point(result, "lookup result", allow_dialog=True)
                await tab.click(point, count=2 if result.get("double") else 1)
        except OperationError as error:
            raise OperationError.from_details({**error.details, "outcome": "unknown"}) from error
        selector = tab.lookup["dialog"] if tab.lookup else None
        tab.lookup = None
        field = self.field_entry(before, field_ref)
        record_load = key_target and not (field and field_value(field) == key and before.get("record_ref"))
        expected = choice["key"] if choice and choice["key_source"] in {"explicit_key", "rendered_key"} else key
        outcome = await self.finish_edit(tab, base, before, field_ref, expected, ignore_dialog=selector, record_load=record_load)
        return {**outcome, **({"lookup_choice": choice} if choice else {})}

    async def save_record(self, tab_id, record_ref):
        self.require_write(tab_id)
        tab = self.tab(tab_id)
        async with tab.lock:
            self.require_write(tab_id, tab)
            base = await self.current_base(tab)
            before = await self.snapshot(tab, base)
            self.require_ready(before)
            if before["record_ref"] != record_ref:
                raise OperationError("record_context_changed", "Inspect the expected record to obtain its current reference.")
            tracked = getattr(tab, "tracked_edits", None)
            if tracked and tracked["context"] != edit_context(record_ref):
                tracked = None
            if before["dirty"] is False and not record_ref.get("draft_id"):
                unchanged = {"tab_id": tab.id, "state": "unchanged", "record_ref": record_ref}
                if tracked and any(edit.get("pending") for edit in tracked["edits"].values()):
                    unchanged["hint"] = "The form is clean. Verify the previously unconfirmed value on this record."
                return unchanged
            await tab.observe_network()
            actual_key = self.record_key(before)

            async def save_control():
                return await self.read(tab, base, "save", screen=record_ref["screen_id"],
                                       expectedKey=actual_key, requiresDraft=not actual_key,
                                       expectedContext={name: record_ref[name] for name in CONTEXT})

            target = await save_control()
            if target.get("availability") == "disabled" and target.get("errors"):
                return {"tab_id": tab.id, "state": "validation_failed", "outcome": "not_applied",
                        "record_ref": record_ref, "validation": target["errors"],
                        **{name: target[name] for name in ("validation_coverage", "validation_truncated") if name in target}}
            point = self.require_point(target, "form Save")
            action = target.get("action") or {"name": "Save", "scope": "form", "aliases": []}
            self.check_command(tab_id, action["name"], action["scope"], tab=tab, aliases=action["aliases"])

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

            async with focus_scope(tab, target, save_control) as current:
                if current.get("action") != target.get("action") or current.get("foreground") is False:
                    raise OperationError("action_focus_unconfirmed", "Inspect the form's Save command again.",
                                         reason="tab_in_background" if current.get("foreground") is False
                                         else "save_command_changed")
                point = self.require_point(current, "form Save")
                clicked = False
                try:
                    await tab.click(point)
                    clicked = True
                except OperationError:
                    pass
            try:
                if not clicked:
                    raise OperationError("save_click_unconfirmed", "The Save click could not be delivered.", "unknown")
                result, confirmed = await self.wait(lambda: self.read(tab, base, "screen_state"), observed,
                                                    phase="save_completion_ms")
            except OperationError:
                result, confirmed = None, False
            if not confirmed and not (result and result["state"] in TERMINAL):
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
                        "validation": result["errors"],
                        **{name: result[name] for name in ("validation_coverage", "validation_truncated") if name in result}}
            tab.observed_dirty = None
            tab.draft = None
            saved_key = self.record_key(result)
            saved_ref = ({name: value for name, value in record_ref.items() if name not in {"draft_id", "key"}}
                         | {"key": saved_key}) if saved_key else None
            saved = {**result, "record_ref": saved_ref}
            completion = {"tab_id": tab.id, "state": "save_unconfirmed", "outcome": "unknown",
                          "verification": "observed_save_completion", "record_ref": saved_ref,
                          "screen": compact(saved), "hint": "Read the edited values on the same record before retrying."}
            if tracked:
                targets = [{**self.persisted_target(edit), "reason": "saved_scope_unsettled"}
                           for edit in tracked["edits"].values()]
                completion.update(verified_edits=0, unverified_edits=targets[:8],
                                  additional_edits=tracked["overflow"] or len(targets) > 8)
            deadline = request_deadline.get()
            try:
                async with asyncio.timeout_at(deadline - 0.1 if deadline is not None else None):
                    persisted = await self.snapshot(tab, base)
            except (OperationError, TimeoutError):
                return completion
            if persisted.get("state") != "ready" or not saved_ref or persisted.get("record_ref") != saved_ref:
                return completion
            if tracked:
                return await self.verify_persisted_edits(tab, base, persisted, tracked)
            return {"tab_id": tab.id, "state": "saved", "record_ref": persisted["record_ref"],
                    "verification": "observed_save_completion", "screen": compact(persisted)}

    @staticmethod
    def track_edit(tab, record_ref, key, witness):
        context = edit_context(record_ref)
        if context is None:
            return
        tracked = getattr(tab, "tracked_edits", None)
        if not tracked or tracked["context"] != context:
            tab.tracked_edits = tracked = {"context": context, "edits": {}, "overflow": False}
        scoped_key = (tuple((part["name"], part.get("container")) for part in witness.get("section_path", [])), key)
        if len(tracked["edits"]) >= 32 and scoped_key not in tracked["edits"]:
            tracked["overflow"] = True
        else:
            tracked["edits"][scoped_key] = witness

    @staticmethod
    def persisted_target(edit):
        if "field" in edit:
            field = edit["field"]
            target = {"field": field["name"] or field["label"]}
            target.update({name: field[name] for name in ("view", "container") if field.get(name)})
        else:
            grid = edit["grid"]
            target = {"grid": grid.get("name") or grid.get("label"), "column": edit["column"]}
            target.update({name: grid[name] for name in ("view", "container") if grid.get(name)})
            if edit["key"]:
                target["key"] = edit["key"]
            elif edit.get("row_id"):
                target["row_id"] = edit["row_id"]
        if edit.get("section_path"):
            target["section_path"] = edit["section_path"]
        return target

    async def verify_persisted_edits(self, tab, base, saved, tracked):
        record_ref = saved.get("record_ref")
        pending = dict(tracked["edits"])
        verified, different, unavailable = 0, [], []
        output = {"tab_id": tab.id, "state": "save_unconfirmed", "outcome": "unknown",
                  "verification": "observed_save_completion", "record_ref": record_ref,
                  "screen": compact(saved)}

        def partial(reason, hint):
            remaining = [{**self.persisted_target(edit), "reason": reason} for edit in pending.values()]
            return {**output, "verified_edits": verified, "unverified_edits": (unavailable + remaining)[:8],
                    "additional_edits": tracked.get("overflow", False) or len(unavailable + remaining) > 8, "hint": hint,
                    **({"state": "save_value_mismatch", "differences": different[:8]} if different else {})}

        if (not record_ref or saved.get("dirty") is True or saved.get("save_enabled") or tab.network
                or saved.get("dialog") or saved.get("grid_editors") or saved.get("busy") or saved.get("record_settling")
                or saved.get("processing_active", saved.get("processing_visible"))):
            return partial("screen_unsettled", "Save completed. Verify the edited values before reloading or retrying.")
        deadline = request_deadline.get()
        loop = asyncio.get_running_loop()
        budget = PERSISTENCE_CHECK_SECONDS if deadline is None else min(PERSISTENCE_CHECK_SECONDS, deadline - loop.time() - 0.1)
        if budget < MIN_PERSISTENCE_CHECK_SECONDS:
            return partial("verification_budget", "Save completed. The remaining call budget cannot cover a verifying "
                          "reload. Refresh this exact record and inspect the edited values.")
        groups = {}
        for edit_id, edit in pending.items():
            path = tuple((part["name"], part.get("container")) for part in edit.get("section_path", []))
            groups.setdefault(path, []).append(edit_id)
        try:
            async with asyncio.timeout(budget):
                started = perf_counter()
                try:
                    fresh = await self.navigate(tab.id, saved["screen_id"], True, refresh_ref=record_ref, locked=True)
                finally:
                    metrics.elapsed("persistence_reload_ms", started)
                if fresh["state"] != "ready" or fresh.get("record_ref") != record_ref:
                    return partial("record_unconfirmed", "The original record could not be verified after refresh.")
                output["screen"] = compact(fresh)
                read_started = perf_counter()
                guard = {"screen": fresh["screen_id"], "expectedKey": self.record_key(fresh),
                         "expectedContext": fresh["context"], "expectedGridDialog": None}
                for path, group in sorted(groups.items(), key=lambda entry: bool(entry[0])):
                    if path:
                        for name, container in path:
                            selection = await self.select_tab(tab.id, fresh["screen_id"], name, container,
                                                              locked=True, record_ref=record_ref)
                            if selection["state"] not in {"selected", "unchanged"}:
                                return partial("section_unconfirmed", "Inspect the remaining edits in their owning tabs.")
                        fresh = await self.snapshot(tab, base)
                        if fresh.get("record_ref") != record_ref or fresh.get("busy") or fresh.get("dialog"):
                            return partial("section_unsettled", "Inspect the remaining edits on the same saved record.")
                        output["screen"] = compact(fresh)
                    for edit_id in group:
                        edit = pending[edit_id]
                        target = self.persisted_target(edit)
                        observed, reason = await self.read_persisted_edit(tab, base, fresh, edit, guard)
                        if reason:
                            unavailable.append({**target, "reason": reason})
                        elif equivalent(observed, edit["value"], edit.get("editor")):
                            verified += 1
                        elif edit.get("pending"):
                            unavailable.append({**target, "reason": "edit_unconfirmed", "observed": observed})
                        else:
                            different.append({**target, "expected": edit["value"], "observed": observed})
                        del pending[edit_id]
                metrics.elapsed("persistence_read_ms", read_started)
        except OperationError as error:
            return partial(error.details["code"], "Save completed. Inspect the remaining edits on the same record.")
        except TimeoutError:
            return partial("verification_budget", "Save completed. Inspect the remaining edits on the same record.")
        tab.tracked_edits = None
        output["verified_edits"] = verified
        if different or unavailable or tracked.get("overflow"):
            return partial("scope_unverified", "Check the differences and any unverified edits on the saved record.")
        output.pop("outcome")
        return {**output, "state": "saved", "verification": "persisted_edits_observed"}

    async def read_persisted_edit(self, tab, base, screen, edit, guard):
        path = edit.get("section_path", [])
        if "field" in edit:
            if edit.get("fallback"):
                original_ref = screen["record_ref"]
                screen = await self.snapshot(tab, base, visible_editor=edit["field"])
                if screen.get("record_ref") != original_ref or screen.get("busy") or screen.get("dialog"):
                    return None, "field_scope_unsettled"
            field = self.field_entry(screen, edit["field"])
            if field and field.get("value_truncated"):
                return None, "field_value_truncated"
            if field and field.get("section_path", []) == path and field_value(field) is not None:
                return field_value(field), None
            return None, "field_unresolved"
        if not (edit["key"] or edit["rendered_key"] or edit.get("row_id")):
            return None, "row_identity_unavailable"

        async def sample():
            return await self.read(tab, base, "grid_cell", ref=edit["grid"], column=edit["column"],
                                   key=edit["key"], rowRenderedKey=edit["rendered_key"], rowId=edit.get("row_id"),
                                   reconcileRow=True, observe_only=True, **guard)

        def settled(cell):
            return not cell.get("busy") and not tab.network and cell.get("matches") == 1

        cell = await sample()
        if path and cell["state"] == "ready" and not settled(cell):
            cell, _ = await self.wait(sample, settled, seconds=0.8)
        if (cell and cell["state"] == "ready" and settled(cell) and not cell.get("grid_editor_open")
                and cell.get("section_path", []) == path and field_value(cell) is not None):
            return field_value(cell), None
        return None, "cell_unresolved_in_rendered_scope"

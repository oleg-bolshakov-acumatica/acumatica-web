import hashlib
import json
import math
import re


SERVICE = "acumatica-site-mcp"
VERSION = "0.6.9"
CONTRACT_VERSION = 1
MAX_MESSAGE = 1024 * 1024
MAX_CALL_SECONDS = 120


class OperationError(Exception):
    def __init__(self, code, message, outcome="not_applied", **context):
        super().__init__(message)
        self.details = {"code": code, "message": message, "outcome": outcome, **context}

    @classmethod
    def from_details(cls, problem):
        context = {key: problem[key] for key in ("fallback", "candidates", "dialog", "dialog_detail", "coverage", "coverage_reason",
                    "popup_closed", "editor_closed", "capability", "editor", "application_build", "obstruction",
                    "availability", "missing", "foreground", "metrics", "property", "busy", "processing",
                    "pending_client_work", "reason", "expected", "dialog_kind", "blocking_tab_id", "recovery_record_ref")
                   if key in problem and len(json_bytes(problem[key])) <= 16000}
        return cls(problem["code"], problem["message"], problem.get("outcome", "unknown"), **context)


def json_bytes(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def decode_json(data):
    def invalid_constant(value):
        raise ValueError(f"Invalid JSON constant: {value}")

    return json.loads(data.decode("utf-8"), parse_constant=invalid_constant)


def object_schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False}


def tool(name, description, properties, required=(), *, read_only=True, destructive=False):
    return {
        "name": name,
        "description": description,
        "inputSchema": object_schema(properties, required),
        "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive},
    }


def string(limit, minimum=1):
    return {"type": "string", "minLength": minimum, "maxLength": limit}


def array(items, limit):
    return {"type": "array", "items": items, "maxItems": limit}


def integer(minimum, maximum):
    return {"type": "integer", "minimum": minimum, "maximum": maximum}


TAB_ID = string(128)
SCREEN_ID = {**string(8), "pattern": r"^[A-Za-z]{2}[0-9]{4}[A-Za-z0-9]{2}$"}
SCREEN_QUERY = {**string(11), "pattern": r"^[A-Za-z]{2}(?:[0-9]{4}[A-Za-z0-9]{2}|\.[0-9]{2}\.[0-9]{2}\.[A-Za-z0-9]{2})$"}
BASE_URL = string(4096)
LABEL = string(256, 0)
KEY = {"type": "object", "minProperties": 1, "maxProperties": 12,
       "additionalProperties": string(1024), "propertyNames": string(256)}
BUSINESS_CONTEXT = {key: {"anyOf": [string(256), {"type": "null"}]} for key in ("tenant", "company", "branch")}
CONTROL = object_schema({
    "tab_id": TAB_ID, "base_url": BASE_URL, "screen_id": SCREEN_ID,
    "name": LABEL, "view": LABEL, "container": LABEL, "label": LABEL, "role": LABEL,
    "record_key": KEY, "draft_id": TAB_ID, "dialog_ref": TAB_ID,
    "context_revision": integer(1, 2147483647),
    "context": object_schema(BUSINESS_CONTEXT, BUSINESS_CONTEXT),
}, ("tab_id", "screen_id"))
SHELL_REF = object_schema({**CONTROL["properties"],
    "business_date": {"anyOf": [string(80), {"type": "null"}]}, "screen_view_ref": TAB_ID,
}, ("tab_id", "base_url", "screen_id", "context", "business_date", "screen_view_ref"))
REFERENCE_DEFAULTS = {"name": "", "view": "", "container": "", "label": "", "role": ""}
ROW_TARGET = object_schema({"grid_ref": CONTROL, "key": KEY, "row_index": integer(0, 100000), "row_id": TAB_ID},
                           ("grid_ref",))
RECORD = object_schema({
    "tab_id": TAB_ID, "base_url": BASE_URL, "screen_id": SCREEN_ID,
    **BUSINESS_CONTEXT, "key": KEY, "draft_id": TAB_ID, "context_revision": integer(1, 2147483647),
}, ("tab_id", "base_url", "screen_id", "tenant", "company", "branch", "key"))
VALUE = {"anyOf": [string(4096, 0), {"type": "boolean"}, {"type": "number"}, {"type": "null"}]}
FILTER_OPERATORS = {
    "equals": "EQ", "not_equals": "NE", "contains": "LIKE", "starts_with": "RLIKE",
    "ends_with": "LLIKE", "greater_than": "GT", "greater_or_equal": "GE",
    "less_than": "LT", "less_or_equal": "LE",
}
# Optional cap on the size of a read result. The backend shrinks lists and marks the result as truncated.
BUDGET = {"max_bytes": integer(1000, 200000)}
WAIT_CONDITION = object_schema({
    "kind": {**string(16), "enum": ["field_value", "dialog_open", "dialog_closed", "grid_rows", "idle"]},
    "field": string(256), "value": VALUE, "name": string(256), "container": string(256),
    "at_least": integer(0, 100000), "equals": integer(0, 100000),
}, ("kind",))
GRID_FILTER = object_schema({"column": string(256), "value": VALUE,
                            "operator": {**string(24), "enum": list(FILTER_OPERATORS)}},
                            ("operator", "value"))
INSPECTION_TARGET = object_schema({
    "kind": {**string(8), "enum": ["fields", "grids", "actions", "tabs"]},
    "name": string(256), "container": string(256), "view": string(256),
    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
}, ("kind",))
TOOLS = {
    definition["name"]: definition
    for definition in [
        tool("list_sites", "List Chrome connection states and recognized Acumatica tabs. Set retry_chrome when ready to approve a previously unconfirmed connection.",
             {"retry_chrome": {"type": "boolean", "default": False}, **BUDGET}),
        tool("open_site", "Open an HTTP or HTTPS Acumatica site in a new Chrome tab.",
             {"url": {"type": "string", "minLength": 1, "maxLength": 4096}}, ("url",),
             read_only=False),
        tool("get_site_info", "Read the Acumatica application build and database version for a tab.",
             {"tab_id": TAB_ID, "refresh": {"type": "boolean", "default": False},
              "source": {**string(5), "enum": ["auto", "about"]}, **BUDGET}, ("tab_id",)),
        tool("inspect_shell", "Read the current Business Date and organization context in the Acumatica header. Choose business_date to resolve an ambiguous locale display using the calendar, organization for the company and branch tree, settings for Settings entries, or link for the same-site screen link. Use ref for shell changes.",
             {"tab_id": TAB_ID, "target": {**string(13), "enum": ["context", "business_date", "organization", "settings", "link"],
              "default": "context"}, **BUDGET}, ("tab_id",), read_only=False),
        tool("set_business_date", "Change Business Date through the Acumatica header calendar. Use the current inspect_shell ref and an ISO date (YYYY-MM-DD). Screen parameters can reset. Inspect the tab again for fresh references.",
             {"tab_id": TAB_ID, "shell_ref": SHELL_REF, "date": {**string(10, 10), "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}},
             ("tab_id", "shell_ref", "date"), read_only=False),
        tool("select_organization", "Switch the current company and branch using exact rendered names or codes from inspect_shell(target=organization). Specify a branch for a company with separate branches. Use the current shell ref and inspect the tab again after switching.",
             {"tab_id": TAB_ID, "shell_ref": SHELL_REF, "company": string(256), "branch": string(256)},
             ("tab_id", "shell_ref", "company"), read_only=False),
        tool("sign_in_demo", "Sign in to the verified site and tenant on a test stand. Use a backend-local training profile or supply username, password and the expected base URL together. The password is typed into the verified login form only and is never returned or logged.",
             {"tab_id": TAB_ID, "profile": string(64), "tenant": string(256), "username": string(256),
              "password": string(4096), "expected_base_url": BASE_URL}, ("tab_id",), read_only=False),
        tool("find_screen", "Search the signed-in Acumatica shell by ScreenID or screen caption. A caption search lists the visible menu entries. With open=true the one exact caption match is clicked and its ScreenID is returned in opened_screen_id.",
             {"tab_id": TAB_ID, "screen_id": SCREEN_QUERY, "query": string(128), "open": {"type": "boolean", "default": False},
              **BUDGET},
             ("tab_id",), read_only=False),
        tool("get_screen_help", "Open contextual Help for the current screen and list its sections. Supply a visible topic title to open it or close to dismiss inline Help.",
             {"tab_id": TAB_ID, "topic": string(256), "wait_ms": {"type": "integer", "minimum": 0, "maximum": 10000},
              "close": {"type": "boolean"}, **BUDGET}, ("tab_id",), read_only=False),
        tool("open_screen", "Open a Modern UI screen by ScreenID, or one record with key (the names of record_ref.key). Use refresh to reload. To explicitly discard changes, pass discard_changes=true with refresh and the current record_ref, or the shared screen_ref on a screen without a record. To abandon a stuck dialog, also supply its observed abandon_dialog_ref. This does not cancel server work. Use detail=full for the whole snapshot.",
             {"tab_id": TAB_ID, "screen_id": SCREEN_ID, "refresh": {"type": "boolean", "default": False},
              "key": KEY, "discard_changes": {"type": "boolean"}, "record_ref": RECORD, "screen_ref": CONTROL,
              "abandon_dialog_ref": TAB_ID,
              "detail": {**string(7), "enum": ["summary", "full"], "default": "summary"}, **BUDGET},
             ("tab_id", "screen_id"), read_only=False),
        tool("inspect_screen", "Inspect the visible Modern UI. The result carries one shared reference (ref): a control reference is ref plus the control's name, view, or container. Supply a target to return only fields, grids, actions, or screen tabs.",
             {"tab_id": TAB_ID, "target": INSPECTION_TARGET, **BUDGET}, ("tab_id",)),
        tool("select_tab", "Select an Acumatica screen tab by exact technical ID or caption, including tabs in overflow. Supply the tab bar container if multiple bars match.",
             {"tab_id": TAB_ID, "screen_id": SCREEN_ID, "tab_name": string(256), "container": string(256)},
             ("tab_id", "screen_id", "tab_name"), read_only=False),
        tool("invoke_action", "Dispatch a rendered form, grid, or dialog command. Supply record_ref or the shared screen_ref on a recordless screen. Grid Delete requires row_target with the observed grid_ref and either its exact key or the current row_index and row_id. Optional expect {field, value} observes a change on the same record.",
             {"tab_id": TAB_ID, "screen_id": SCREEN_ID, "command": string(256),
              "scope": {**string(6), "enum": ["form", "grid", "dialog"]}, "container": string(256), "record_ref": RECORD,
              "screen_ref": CONTROL, "row_target": ROW_TARGET,
              "expect": object_schema({"field": string(256), "value": VALUE}, ("field", "value"))},
             ("tab_id", "screen_id", "command"), read_only=False, destructive=True),
        tool("get_operation_status", "Read visible LongRun and processing status. Pass the last observation_id as after to wait briefly for a change.",
             {"tab_id": TAB_ID, "after": {**string(24, 24), "pattern": r"[0-9a-f]{24}"},
              "wait_ms": {"type": "integer", "minimum": 0, "maximum": 5000}, **BUDGET}, ("tab_id",)),
        tool("read_trace", "Read bounded messages from Trace opened by the source screen. Optionally read stack frames for the first matching message.",
             {"tab_id": TAB_ID, "limit": {"type": "integer", "minimum": 1, "maximum": 20},
              "severity": {**string(8), "enum": ["problems", "error", "warning", "all"]},
              "include_stack": {"type": "boolean"},
              "request_index": {"type": "integer", "minimum": 0, "maximum": 9}, **BUDGET}, ("tab_id",), read_only=False),
        tool("read_grid", "Read a bounded range in the verified grid scope. Starts at the current page or viewport unless start=first requests the first window. Check coverage before concluding that a key is absent. Use details for column metadata.",
             {"tab_id": TAB_ID, "grid_ref": CONTROL, "limit": {"type": "integer", "minimum": 1, "maximum": 200},
              "columns": array(string(256), 40), "details": {"type": "boolean", "default": False},
              "start": {**string(7), "enum": ["current", "first"]}, **BUDGET},
             ("tab_id", "grid_ref", "limit")),
        tool("set_grid_cell", "Edit a supported visible grid editor. Use the exact business key or a current row_index and row_id. For a checkbox pass a boolean, for a selector an exact key, and for a drop-down an exact choice. For a dialog grid include dialog_ref. Saving remains separate.",
             {"tab_id": TAB_ID, "grid_ref": CONTROL, "key": KEY, "row_index": integer(0, 100000), "row_id": TAB_ID,
              "column": string(256), "value": VALUE, "editor_role": {**string(7), "enum": ["textbox"]}},
             ("tab_id", "grid_ref", "column", "value"), read_only=False),
        tool("filter_grid", "Apply a grid filter using its visible UI. For a grid in the active dialog, use quick search (contains without a column) with the current dialog_ref.",
             {"tab_id": TAB_ID, "grid_ref": CONTROL, "filter": GRID_FILTER},
             ("tab_id", "grid_ref", "filter"), read_only=False),
        tool("open_record", "Open a record through the visible link of the row matching the exact business key in the supplied grid_ref.",
             {"tab_id": TAB_ID, "grid_ref": CONTROL, "key": KEY},
             ("tab_id", "grid_ref", "key"), read_only=False),
        tool("new_record", "Open a blank record with the screen's Insert or New action. The result is a compact summary with a shared reference.",
             {"tab_id": TAB_ID}, ("tab_id",), read_only=False),
        tool("set_field", "Enter a field value on the current form and observe dependent changes. For a rich-text field pass plain text and its observed field reference. For a visible textbox outside the standard adapter, pass visible_editor=true with its exact label, role textbox, and container.",
             {"tab_id": TAB_ID, "field_ref": CONTROL, "value": VALUE, "visible_editor": {"type": "boolean"}},
             ("tab_id", "field_ref", "value"), read_only=False),
        tool("select_lookup", "Choose a unique exact key in the field's lookup dialog.",
             {"tab_id": TAB_ID, "field_ref": CONTROL, "key": string(1024)},
             ("tab_id", "field_ref", "key"), read_only=False),
        tool("open_lookup", "Open a field's lookup and return rendered choices, including each observed key, caption, and the source of the key.",
             {"tab_id": TAB_ID, "field_ref": CONTROL, **BUDGET}, ("tab_id", "field_ref"), read_only=False),
        tool("save_record", "Save the expected record after checking its current Acumatica context.",
             {"tab_id": TAB_ID, "record_ref": RECORD}, ("tab_id", "record_ref"),
             read_only=False, destructive=True),
        tool("wait_for", "Wait until the screen reaches a state: a field value, an open or closed dialog, a grid row count, or no busy indicator. Returns met or not met with the observed state.",
             {"tab_id": TAB_ID, "condition": WAIT_CONDITION, "timeout_ms": integer(100, 20000), **BUDGET},
             ("tab_id", "condition")),
        tool("diagnose_screen", "Collect the evidence for a screen problem in one call: ScreenID, context, errors, dialog, operation state, the cached versions, and optionally Trace messages.",
             {"tab_id": TAB_ID, "include_trace": {"type": "boolean", "default": False},
              "trace_limit": integer(1, 20), **BUDGET}, ("tab_id",), read_only=False),
        tool("read_record", "Read the open record in one call: header values, the fields and bounded grid rows of the listed screen tabs. It selects those tabs and does not edit anything.",
             {"tab_id": TAB_ID, "tabs": array(string(256), 8), "grid_limit": integer(1, 50), **BUDGET},
             ("tab_id",), read_only=False),
        tool("read_visible", "Fallback read: the rendered text and controls (kind, caption, name, enabled, value) of the active dialog, the screen, or one container. Use it when a specialized tool cannot show what is on the page.",
             {"tab_id": TAB_ID, "scope": {**string(9), "enum": ["screen", "dialog", "container"], "default": "screen"},
              "container": string(256), **BUDGET}, ("tab_id",)),
        tool("press_control", "Fallback action: click a verified visible control. Grid Delete requires the same row_target as invoke_action. To dismiss an owned popup, use role=popup and its observed ref as the label. The same record and policy guards apply.",
             {"tab_id": TAB_ID, "screen_id": SCREEN_ID, "label": string(256),
              "role": {**string(8), "enum": ["button", "link", "tab", "menuitem", "checkbox", "popup"]},
              "container": string(256), "record_ref": RECORD, "screen_ref": CONTROL, "row_target": ROW_TARGET,
              "expect": object_schema({"field": string(256), "value": VALUE}, ("field", "value"))},
             ("tab_id", "screen_id", "label"), read_only=False, destructive=True),
        tool("set_tab_mode", "Restrict a tab to read-only. Every operation that edits, saves, or runs a changing command is then refused for that tab. The restriction cannot be lifted through this contract.",
             {"tab_id": TAB_ID, "mode": {**string(9), "enum": ["read_only"]}}, ("tab_id", "mode"), read_only=False),
        tool("get_evidence", "Return the bounded log of this backend's calls and observations, newest last, for citing what was seen. Supply a tab_id to limit it to one tab.",
             {"tab_id": TAB_ID, "limit": integer(1, 100), **BUDGET}, ()),
    ]
}


def matches(rule, value):
    if "anyOf" in rule:
        return any(matches(option, value) for option in rule["anyOf"])
    kind = rule["type"]
    if kind == "object":
        if not isinstance(value, dict) or not rule.get("minProperties", 0) <= len(value) <= rule.get("maxProperties", 32):
            return False
        if set(rule.get("required", ())) - value.keys():
            return False
        properties = rule.get("properties", {})
        additional = rule.get("additionalProperties", False)
        if "propertyNames" in rule and not all(matches(rule["propertyNames"], key) for key in value):
            return False
        return all(bool(property_rule := properties.get(key, additional)) and matches(property_rule, item)
                   for key, item in value.items())
    if kind == "string":
        return (isinstance(value, str) and rule["minLength"] <= len(value) <= rule["maxLength"]
                and ("enum" not in rule or value in rule["enum"])
                and ("pattern" not in rule or bool(re.fullmatch(rule["pattern"], value))))
    if kind == "integer":
        return type(value) is int and rule["minimum"] <= value <= rule["maximum"]
    if kind == "number":
        return (type(value) is int and abs(value) <= 2 ** 53 - 1
                or type(value) is float and math.isfinite(value))
    if kind == "array":
        return (isinstance(value, list) and len(value) <= rule["maxItems"]
                and all(matches(rule["items"], item) for item in value))
    if kind == "boolean":
        return type(value) is bool
    return value is None


def schema_problem(rule, value, path=""):
    if rule.get("type") == "object" and isinstance(value, dict):
        properties = rule.get("properties", {})
        missing = [key for key in rule.get("required", ()) if key not in value]
        if missing:
            return {"missing": [path + key for key in missing]}
        for key in value:
            if key not in properties and not rule.get("additionalProperties", False):
                problem = {"candidates": list(properties)}
                if isinstance(key, str) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", key):
                    problem["property"] = path + key
                return problem
            if key in properties and not matches(properties[key], value[key]):
                return schema_problem(properties[key], value[key], path + key + ".")
    if not path:
        return {}
    # The constraint the value failed, so the caller can correct it without reading the whole schema.
    expected = {key: rule[key] for key in ("type", "enum", "minimum", "maximum", "minLength", "maxLength", "maxItems")
                if key in rule}
    if "enum" in expected:
        expected["enum"] = expected["enum"][:12]
    return {"property": path.rstrip("."), **({"expected": expected} if expected else {})}


def validate_arguments(name, args):
    if not isinstance(name, str) or name not in TOOLS:
        raise OperationError("unknown_operation", "Choose an operation from tools/list.")
    schema = TOOLS[name]["inputSchema"]
    if not matches(schema, args):
        raise OperationError("invalid_arguments", f"Arguments for {name} do not match its published schema.",
                             **schema_problem(schema, args))
    defaults = {key: rule["default"] for key, rule in schema["properties"].items() if "default" in rule}
    arguments = {**defaults, **args}
    for ref_name in ("field_ref", "grid_ref"):
        if ref_name in arguments:
            reference = {**REFERENCE_DEFAULTS, **arguments[ref_name]}
            if not reference["name"] and not reference["label"]:
                raise OperationError("invalid_arguments", f"{ref_name} needs a name or a label.")
            arguments[ref_name] = reference
    if name == "find_screen" and ("screen_id" in arguments) == ("query" in arguments):
        raise OperationError("invalid_arguments", "find_screen needs exactly one of screen_id or query.")
    row = arguments if name == "set_grid_cell" else arguments.get("row_target")
    if row is not None:
        if ("key" in row) == ("row_index" in row):
            raise OperationError("invalid_arguments", "Supply exactly one of key or row_index for the target row.")
        if ("row_index" in row) != ("row_id" in row):
            raise OperationError("invalid_arguments", "Use row_index together with its row_id from read_grid.")
        if row is not arguments and not (row["grid_ref"].get("name") or row["grid_ref"].get("label")):
            raise OperationError("invalid_arguments", "row_target.grid_ref needs a name or label.")
    return arguments


def envelope(**fields):
    return {"service": SERVICE, "contract_version": CONTRACT_VERSION, **fields}


# Identifies the published tool catalog. The backend reports it, and the facade compares it with its own copy.
CATALOG = hashlib.sha256(json_bytes(TOOLS)).hexdigest()[:16]

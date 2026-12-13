import json
import math
import re


SERVICE = "acumatica-site-mcp"
VERSION = "0.2.2"
CONTRACT_VERSION = 1
MAX_MESSAGE = 1024 * 1024
MAX_CALL_SECONDS = 120


class OperationError(Exception):
    def __init__(self, code, message, outcome="not_applied", **context):
        super().__init__(message)
        self.details = {"code": code, "message": message, "outcome": outcome, **context}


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


TAB_ID = string(128)
SCREEN_ID = {**string(8), "pattern": r"^[A-Za-z]{2}[0-9]{4}[A-Za-z0-9]{2}$"}
SCREEN_QUERY = {**string(11), "pattern": r"^[A-Za-z]{2}(?:[0-9]{4}[A-Za-z0-9]{2}|\.[0-9]{2}\.[0-9]{2}\.[A-Za-z0-9]{2})$"}
BASE_URL = string(4096)
LABEL = string(256, 0)
KEY = {"type": "object", "minProperties": 1, "maxProperties": 12,
       "additionalProperties": string(1024), "propertyNames": string(256)}
CONTROL = object_schema({
    "tab_id": TAB_ID, "base_url": BASE_URL, "screen_id": SCREEN_ID,
    "name": LABEL, "view": LABEL, "container": LABEL, "label": LABEL, "role": LABEL,
    "record_key": KEY, "draft_id": TAB_ID,
}, ("tab_id", "base_url", "screen_id", "name", "view", "container", "label", "role"))
RECORD = object_schema({
    "tab_id": TAB_ID, "base_url": BASE_URL, "screen_id": SCREEN_ID,
    "tenant": {"anyOf": [string(256), {"type": "null"}]}, "company": {"anyOf": [string(256), {"type": "null"}]},
    "branch": {"anyOf": [string(256), {"type": "null"}]}, "key": KEY, "draft_id": TAB_ID,
}, ("tab_id", "base_url", "screen_id", "tenant", "company", "branch", "key"))
VALUE = {"anyOf": [string(4096, 0), {"type": "boolean"}, {"type": "number"}, {"type": "null"}]}
FILTER_OPERATORS = {
    "equals": "EQ", "not_equals": "NE", "contains": "LIKE", "starts_with": "RLIKE",
    "ends_with": "LLIKE", "greater_than": "GT", "greater_or_equal": "GE",
    "less_than": "LT", "less_or_equal": "LE",
}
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
             {"retry_chrome": {"type": "boolean", "default": False}}),
        tool("open_site", "Open an HTTP or HTTPS Acumatica site in a new Chrome tab.",
             {"url": {"type": "string", "minLength": 1, "maxLength": 4096}}, ("url",),
             read_only=False),
        tool("get_site_info", "Read the Acumatica application build and database version for a tab.",
             {"tab_id": TAB_ID, "refresh": {"type": "boolean", "default": False},
              "source": {**string(5), "enum": ["auto", "about"]}}, ("tab_id",)),
        tool("sign_in_demo", "Sign in to the verified site and tenant using a backend-local training profile.",
             {"tab_id": TAB_ID, "profile": string(64), "tenant": string(256)}, ("tab_id",), read_only=False),
        tool("find_screen", "Search the signed-in Acumatica shell for a ScreenID without opening a record.",
             {"tab_id": TAB_ID, "screen_id": SCREEN_QUERY}, ("tab_id", "screen_id"), read_only=False),
        tool("get_screen_help", "Open contextual Help for the current screen and list its sections. Supply a visible topic title to open it or close to dismiss inline Help.",
             {"tab_id": TAB_ID, "topic": string(256), "wait_ms": {"type": "integer", "minimum": 0, "maximum": 10000},
              "close": {"type": "boolean"}}, ("tab_id",), read_only=False),
        tool("open_screen", "Open a Modern UI screen by ScreenID.",
             {"tab_id": TAB_ID, "screen_id": SCREEN_ID, "refresh": {"type": "boolean", "default": False}},
             ("tab_id", "screen_id"), read_only=False),
        tool("inspect_screen", "Inspect the visible Modern UI and obtain record and control references. Supply a target to return only fields, grids, actions, or screen tabs.",
             {"tab_id": TAB_ID, "target": INSPECTION_TARGET}, ("tab_id",)),
        tool("select_tab", "Select an Acumatica screen tab by exact technical ID or caption, including tabs in overflow. Supply the tab bar container if multiple bars match.",
             {"tab_id": TAB_ID, "screen_id": SCREEN_ID, "tab_name": string(256), "container": string(256)},
             ("tab_id", "screen_id", "tab_name"), read_only=False),
        tool("invoke_action", "Dispatch a supported Acumatica form or grid action and report any observed transition. Supply the current record reference and scope as applicable.",
             {"tab_id": TAB_ID, "screen_id": SCREEN_ID, "command": string(256),
              "scope": {**string(4), "enum": ["form", "grid"]}, "container": string(256), "record_ref": RECORD},
             ("tab_id", "screen_id", "command"), read_only=False, destructive=True),
        tool("get_operation_status", "Read visible LongRun and processing status. Pass the last observation_id as after to wait briefly for a change.",
             {"tab_id": TAB_ID, "after": {**string(24, 24), "pattern": r"[0-9a-f]{24}"},
              "wait_ms": {"type": "integer", "minimum": 0, "maximum": 5000}}, ("tab_id",)),
        tool("read_trace", "Read bounded messages from Trace opened by the source screen. Optionally read stack frames for the first matching message.",
             {"tab_id": TAB_ID, "limit": {"type": "integer", "minimum": 1, "maximum": 20},
              "severity": {**string(8), "enum": ["problems", "error", "warning", "all"]},
              "include_stack": {"type": "boolean"},
              "request_index": {"type": "integer", "minimum": 0, "maximum": 9}}, ("tab_id",), read_only=False),
        tool("read_grid", "Read bounded grid rows and report actual coverage.",
             {"tab_id": TAB_ID, "grid_ref": CONTROL, "limit": {"type": "integer", "minimum": 1, "maximum": 200}},
             ("tab_id", "grid_ref", "limit")),
        tool("set_grid_cell", "Edit a visible text, numeric, or date grid cell with an exact business row key. Saving remains a separate operation.",
             {"tab_id": TAB_ID, "grid_ref": CONTROL, "key": KEY, "column": string(256), "value": VALUE},
             ("tab_id", "grid_ref", "key", "column", "value"), read_only=False),
        tool("filter_grid", "Apply an Acumatica grid filter using its visible UI.",
             {"tab_id": TAB_ID, "grid_ref": CONTROL, "filter": GRID_FILTER},
             ("tab_id", "grid_ref", "filter"), read_only=False),
        tool("open_record", "Open the row matching an exact business key through its visible link.",
             {"tab_id": TAB_ID, "grid_ref": CONTROL, "key": KEY},
             ("tab_id", "grid_ref", "key"), read_only=False),
        tool("new_record", "Open a blank record with the screen's Insert or New action.",
             {"tab_id": TAB_ID}, ("tab_id",), read_only=False),
        tool("set_field", "Enter a field value on the current form and observe dependent changes.",
             {"tab_id": TAB_ID, "field_ref": CONTROL, "value": VALUE},
             ("tab_id", "field_ref", "value"), read_only=False),
        tool("select_lookup", "Choose a unique exact key in the field's lookup dialog.",
             {"tab_id": TAB_ID, "field_ref": CONTROL, "key": string(1024)},
             ("tab_id", "field_ref", "key"), read_only=False),
        tool("open_lookup", "Open a field's lookup and return the rendered option keys.",
             {"tab_id": TAB_ID, "field_ref": CONTROL}, ("tab_id", "field_ref"), read_only=False),
        tool("save_record", "Save the expected record after checking its current Acumatica context.",
             {"tab_id": TAB_ID, "record_ref": RECORD}, ("tab_id", "record_ref"),
             read_only=False, destructive=True),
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
    if kind == "boolean":
        return type(value) is bool
    return value is None


def validate_arguments(name, args):
    if not isinstance(name, str) or name not in TOOLS:
        raise OperationError("unknown_operation", "Choose an operation from tools/list.")
    schema = TOOLS[name]["inputSchema"]
    if not matches(schema, args):
        raise OperationError("invalid_arguments", f"Arguments for {name} do not match its published schema.")
    defaults = {key: rule["default"] for key, rule in schema["properties"].items() if "default" in rule}
    return {**defaults, **args}


def envelope(**fields):
    return {"service": SERVICE, "contract_version": CONTRACT_VERSION, **fields}

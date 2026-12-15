"""Apply the caller's byte limit to a serialized MCP result."""
from copy import deepcopy

from acumatica_contract import json_bytes


def size(value):
    return len(json_bytes(value))


def reductions(result):
    """Keep record references, column metadata and remaining grid rows intact."""
    for key, value in result.items():
        if isinstance(value, list) and value and key != "columns":
            yield size(value), result, key, value
            if key == "grids":
                for grid in value:
                    if isinstance(grid, dict):
                        yield from reductions(grid)
        elif isinstance(value, dict) and key not in {"ref", "record_ref", "record", "context", "metrics"}:
            yield from reductions(value)
        elif isinstance(value, str) and key in {"text", "excerpt", "message", "hint"} and len(value) > 160:
            yield size(value), result, key, value


def mark_rows(result):
    if "coverage" in result:
        if result["coverage"] in {"requested_range", "page"}:
            result["coverage"] = "rendered_rows"
        result["coverage_reason"] = "response_budget"
    if "more_rows" in result:
        result["more_rows"] = True
    if not result["rows"]:
        result["empty_confirmed"] = False


def fit(result, max_bytes):
    if size(result) <= max_bytes:
        return result, False
    result = deepcopy(result)
    budget = {"max_bytes": max_bytes, "hint": "Narrow the target, lower the limit, or select fewer columns."}
    result.update(truncated=True, response_budget=budget)
    for _ in range(32):
        if size(result) <= max_bytes:
            return result, True
        candidates = list(reductions(result))
        if not candidates:
            break
        _, owner, key, value = max(candidates, key=lambda item: item[0])
        owner[key] = value[:len(value) // 2]
        if key == "rows":
            mark_rows(owner)
        if key == "grids":
            owner["omitted_grids"] = owner.get("omitted_grids", 0) + len(value) - len(owner[key])
    summary = {**{key: result[key] for key in ("tab_id", "state", "outcome", "code", "condition") if key in result},
               "truncated": True, "response_budget": budget}
    summary.setdefault("state", "response_truncated")
    if "rows" in result:
        summary.update(rows=[], columns=[], empty_confirmed=False, coverage="rendered_rows",
                       coverage_reason="response_budget")
    if "metrics" in result:
        summary["metrics"] = result["metrics"]
    for key in ("record_ref", "ref"):
        if key in result:
            if size({**summary, key: result[key]}) + 32 <= max_bytes:
                summary[key] = result[key]
            else:
                summary["reference_omitted"] = True
    return summary, True

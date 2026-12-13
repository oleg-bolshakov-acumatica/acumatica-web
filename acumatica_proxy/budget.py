"""Response budget: shrink a read result to a caller-set size and mark it as truncated."""
from acumatica_contract import json_bytes


def size(value):
    return len(json_bytes(value))


def lists(value, path=()):
    """Yield the path and length of every list in a result, at most two levels deep."""
    if isinstance(value, dict) and len(path) < 2:
        for key, item in value.items():
            if isinstance(item, list):
                yield path + (key,), len(item)
            else:
                yield from lists(item, path + (key,))


def node(value, path):
    for key in path[:-1]:
        value = value[key]
    return value


def fit(result, max_bytes):
    """Halve the largest lists until the serialized result fits. Return the result and whether it was cut."""
    if size(result) <= max_bytes:
        return result, False
    result = {**result}
    cut = False
    for _ in range(64):
        if size(result) <= max_bytes:
            break
        candidates = [(size(node(result, path)[path[-1]]), path, count) for path, count in lists(result) if count > 1]
        if not candidates:
            # No list left to cut. Shorten the longest text.
            texts = [(len(value), key) for key, value in result.items() if isinstance(value, str) and len(value) > 200]
            if not texts:
                break
            length, key = max(texts)
            result[key] = result[key][:max(200, length // 2)]
            cut = True
            continue
        _, path, count = max(candidates, key=lambda item: item[0])
        parent = result
        for key in path[:-1]:
            parent[key] = {**parent[key]}
            parent = parent[key]
        parent[path[-1]] = parent[path[-1]][:max(1, count // 2)]
        cut = True
    if cut:
        result["truncated"] = True
        result["response_budget"] = {"max_bytes": max_bytes,
                                     "hint": "Narrow the target, lower the limit, or select fewer columns."}
        if "coverage" in result:
            result["coverage"] = "rendered_rows" if result["coverage"] == "requested_range" else result["coverage"]
            result["coverage_reason"] = "response_budget"
    return result, cut

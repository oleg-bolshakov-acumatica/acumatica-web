import argparse
from math import ceil
from pathlib import Path
import sys
from time import perf_counter

from acumatica_contract import OperationError, json_bytes
from acumatica_contract.config import Config

from .mcp_session import StdioSession


def p(values, percentile):
    return round(sorted(values)[ceil(len(values) * percentile) - 1], 3)


def sample(session, name, args, count):
    session.tool(name, **args)
    results = []
    for _ in range(count):
        start = perf_counter()
        result = session.tool(name, **args)
        elapsed = (perf_counter() - start) * 1000
        results.append({"elapsed_ms": elapsed, "response_bytes": len(json_bytes(result)),
                        "returned_rows": len(result["rows"]) if "rows" in result else None,
                        **result.get("metrics", {})})
    summary = {"operation": name, "samples": count}
    for key in results[0]:
        values = [entry[key] for entry in results if entry.get(key) is not None]
        if values:
            summary[key] = {"p50": p(values, 0.50), "p95": p(values, 0.95)}
    return summary


def main():
    parser = argparse.ArgumentParser(description="Measure the warm read path through the stdio facade.")
    parser.add_argument("--config", type=Path, default=Path(".local/config.json"))
    parser.add_argument("--tab-id", required=True)
    parser.add_argument("--grid", help="Technical name of a visible grid for the 50-row sample.")
    parser.add_argument("--field", help="Technical name of a field for the targeted inspection sample.")
    parser.add_argument("--operation-status", action="store_true", help="Sample the immediate operation status read.")
    parser.add_argument("--runs", type=int, default=10)
    args = parser.parse_args()
    if not 2 <= args.runs <= 100:
        parser.error("--runs must be between 2 and 100.")
    config = Config(args.config)
    with StdioSession(args.config, config.timeout + 6) as session:
        tab = {"tab_id": args.tab_id}
        inspection = session.tool("inspect_screen", **tab)
        if inspection["state"] != "ready":
            raise OperationError(inspection["state"], "Open a Modern UI screen before sampling.")
        cases = [("list_sites", {}), ("inspect_screen", tab), ("get_site_info", tab)]
        if args.field:
            cases.append(("inspect_screen", {**tab, "target": {"kind": "fields", "name": args.field}}))
        if args.operation_status:
            cases.append(("get_operation_status", tab))
        if args.grid:
            grids = [{**inspection["ref"], **{key: item[key] for key in ("name", "view", "container")}}
                     for item in inspection["grids"] if item["name"] == args.grid]
            if len(grids) != 1:
                raise OperationError("grid_unavailable", "Choose a unique, visible grid.")
            cases.append(("read_grid", {**tab, "grid_ref": grids[0], "limit": 50}))
        print(json_bytes([sample(session, operation, payload, args.runs)
                          for operation, payload in cases]).decode())


if __name__ == "__main__":
    try:
        main()
    except (OSError, OperationError, ValueError) as error:
        print(f"Benchmark failed: {error}", file=sys.stderr)
        sys.exit(1)

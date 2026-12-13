import argparse
from pathlib import Path
import sys

from acumatica_contract import OperationError, json_bytes
from acumatica_mcp.backend import BackendClient

from .mcp_session import StdioSession


def main():
    parser = argparse.ArgumentParser(description="Check the backend or stdio facade independently.")
    parser.add_argument("component", choices=("backend", "facade"))
    parser.add_argument("--config", type=Path, default=Path(".local/config.json"))
    parser.add_argument("--invoke", action="store_true", help="Also call list_sites through the facade.")
    args = parser.parse_args()
    client = BackendClient(args.config)
    if args.component == "facade":
        timeout = client.config().timeout + 6 if args.invoke else 10
        with StdioSession(args.config, timeout) as session:
            catalog = session.request("tools/list")
            print(json_bytes({"revision": session.revision,
                              "tools": [tool["name"] for tool in catalog["tools"]]}).decode())
            if args.invoke:
                print(json_bytes(session.tool("list_sites")).decode())
    else:
        config = client.config()
        print(json_bytes(client.request(config, "GET", "/health")).decode())
        print(json_bytes(client.request(config, "GET", "/status")).decode())


if __name__ == "__main__":
    try:
        main()
    except (OSError, OperationError, ValueError) as error:
        print(f"Smoke check failed: {error}", file=sys.stderr)
        sys.exit(1)

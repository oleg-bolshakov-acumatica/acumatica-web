import argparse
import json
from pathlib import Path
import sys
import tomllib

from acumatica_contract import OperationError, json_bytes
from acumatica_mcp.backend import BackendClient

from .mcp_session import StdioSession


def registered_config(workspace):
    def read_json(path):
        return json.loads(path.read_text(encoding="utf-8-sig"))

    try:
        client = read_json(workspace / "web-mcp" / "DELIVERY.json")["client"]
        if client == "codex":
            registry = tomllib.loads((workspace / ".codex" / "config.toml").read_text(encoding="utf-8-sig"))
            args = registry["mcp_servers"]["acumatica-site-mcp"]["args"]
        elif client == "claude":
            registry = read_json(workspace / ".mcp.json")
            args = registry["mcpServers"]["acumatica-site-mcp"]["args"]
        else:
            raise ValueError("Unknown delivery client")
        return workspace / args[args.index("--config") + 1]
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        raise OperationError("invalid_config", "Check --config in the installed acumatica-site-mcp registration.") from error


def describe_target(client, component):
    config = client.config(validate_token=False)
    print(json_bytes({"component": component, "selected_config": str(client.path.resolve()),
                      "backend_config": str(config.path), "endpoint": f"127.0.0.1:{config.port}"}).decode(), flush=True)
    return config


def main():
    parser = argparse.ArgumentParser(description="Check the backend or stdio facade independently.")
    parser.add_argument("component", choices=("backend", "facade"))
    location = parser.add_mutually_exclusive_group()
    location.add_argument("--config", type=Path)
    location.add_argument("--workspace", type=Path, help="Use the installed owner config or facade registration.")
    parser.add_argument("--invoke", action="store_true", help="Also call list_sites through the facade.")
    args = parser.parse_args()
    path = args.config or Path(".local/config.json")
    if args.workspace is not None:
        path = (registered_config(args.workspace) if args.component == "facade" else
                args.workspace / "web-proxy" / ".local" / "config.json")
    client = BackendClient(path)
    if args.component == "facade":
        timeout = describe_target(client, args.component).timeout + 6 if args.invoke else 10
        with StdioSession(path, timeout) as session:
            catalog = session.request("tools/list")
            print(json_bytes({"revision": session.revision,
                              "selected_config": str(path.resolve()),
                              "tools": [tool["name"] for tool in catalog["tools"]]}).decode())
            if args.invoke:
                print(json_bytes(session.tool("list_sites")).decode())
    else:
        config = describe_target(client, args.component)
        print(json_bytes(client.check_health(config)).decode())
        print(json_bytes(client.request(config, "GET", "/status")).decode())


if __name__ == "__main__":
    try:
        main()
    except OperationError as error:
        print(f"Smoke check failed [{error.details['code']}]: {error}", file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError) as error:
        print(f"Smoke check failed: {error}", file=sys.stderr)
        sys.exit(1)

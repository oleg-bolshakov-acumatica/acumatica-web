"""Developer helper: call one MCP tool through a fresh facade process.

A fresh facade per call avoids `contract_mismatch` in a long agent session after the tool catalog changed.
Usage: python -m scripts.call_tool <tool> '<json arguments>' [max_chars] [--config .local/config.json]
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from acumatica_contract import OperationError  # noqa: E402
from mcp_session import StdioSession  # noqa: E402


def main(argv):
    config = ROOT / ".local" / "config.json"
    if "--config" in argv:
        index = argv.index("--config")
        config = Path(argv[index + 1]).resolve()
        argv = argv[:index] + argv[index + 2:]
    name = argv[0]
    arguments = json.loads(argv[1]) if len(argv) > 1 else {}
    limit = int(argv[2]) if len(argv) > 2 else 6000
    with StdioSession(config, timeout=60) as session:
        try:
            result = session.tool(name, **arguments)
        except OperationError as error:
            result = {"error": error.details}
    text = json.dumps(result, ensure_ascii=False)
    print(text[:limit] + (" ..." if len(text) > limit else ""))


if __name__ == "__main__":
    main(sys.argv[1:])

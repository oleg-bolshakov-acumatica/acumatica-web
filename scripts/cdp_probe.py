"""Developer probe: evaluate JavaScript in the page's main world of one managed Chrome tab.

Modern UI application objects (Aurelia view models such as `qp-grid` rows or `qp-tool-bar` menus) are visible only
in the main world. Use this to confirm a mechanism before changing the adapter; product code reads the main world
only through the fixed reader `acumatica_proxy/dom/page_state.js`. Probes are read-only by convention.
Usage: python -m scripts.cdp_probe <url-substring> <file.js or expression> [--profile .local/chrome]
"""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from acumatica_proxy.cdp import CDP, WebSocket  # noqa: E402


async def probe(match, source, profile):
    lines = (profile / "DevToolsActivePort").read_text().splitlines()
    cdp = CDP(await WebSocket.connect(f"ws://127.0.0.1:{lines[0]}{lines[1]}", 5), 30, lambda *args: None)
    try:
        targets = (await cdp.call("Target.getTargets"))["targetInfos"]
        pages = [item for item in targets if item["type"] == "page" and match in item["url"]]
        if len(pages) != 1:
            print(json.dumps([item["url"] for item in targets if item["type"] == "page"], indent=1))
            return
        session = (await cdp.call("Target.attachToTarget", {"targetId": pages[0]["targetId"], "flatten": True}))["sessionId"]
        path = Path(source)
        expression = path.read_text(encoding="utf-8") if path.suffix == ".js" and path.exists() else source
        result = await cdp.call("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                                     "awaitPromise": True}, session=session)
        value = result["exceptionDetails"] if "exceptionDetails" in result else result["result"].get("value")
        print(json.dumps(value, indent=1, ensure_ascii=False)[:20000])
        await cdp.call("Target.detachFromTarget", {"sessionId": session})
    finally:
        await cdp.close()


if __name__ == "__main__":
    args = sys.argv[1:]
    profile = ROOT / ".local" / "chrome"
    if "--profile" in args:
        index = args.index("--profile")
        profile = Path(args[index + 1]).resolve()
        args = args[:index] + args[index + 2:]
    asyncio.run(probe(args[0], args[1], profile))

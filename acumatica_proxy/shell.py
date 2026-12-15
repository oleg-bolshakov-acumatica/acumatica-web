import asyncio
from pathlib import Path
from time import perf_counter

from acumatica_contract import OperationError, json_bytes
from . import metrics
from .text_input import DOM_TEXT_INPUT


DOM = Path(__file__).with_name("dom")
SHELL = (DOM / "shell.js").read_text(encoding="utf-8")
TRANSIENT = {"cdp_command_failed", "page_evaluation_failed"}


async def wait_for(collect, done, seconds):
    start = perf_counter()
    deadline = asyncio.get_running_loop().time() + seconds
    interval = 0.075
    try:
        while True:
            try:
                observed = await collect()
            except OperationError as error:
                if error.details["code"] not in TRANSIENT:
                    raise
            else:
                if done(observed):
                    return observed
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return None
            await asyncio.sleep(min(interval, remaining))
            interval = min(interval * 1.5, 0.3)
    finally:
        metrics.elapsed("ui_wait_ms", start)


async def observe(tab, base, origin, mode, **kwargs):
    data = {"base": base, "mode": mode, **kwargs}
    result = await tab.evaluate(f"({SHELL})({json_bytes(data).decode()}, {DOM_TEXT_INPUT})", origin=origin)
    if not isinstance(result, dict):
        raise OperationError("page_evaluation_failed", "The Acumatica shell did not return its control state.")
    if result.get("state") == "tab_site_changed":
        raise OperationError("tab_site_changed", "The tab left the verified Acumatica site.")
    return result


async def open_settings_item(tab, base, origin, item, *, ready_seconds=2):
    if tab.dialog:
        raise OperationError("manual_dialog", "Resolve the current Chrome dialog first.")
    await tab.command("Page.bringToFront")

    async def read():
        return await observe(tab, base, origin, "settings", item=item)

    state = await wait_for(read, lambda result: result.get("point") or result.get("opener") or
                           (ready_seconds <= 2 and result.get("blocked")), ready_seconds)
    if state and state.get("opener"):
        await tab.click(state["opener"])
        state = await wait_for(read, lambda result: result.get("point") or result.get("blocked"),
                               3 if ready_seconds > 2 else 1.5)
    if not state or not state.get("point"):
        raise OperationError("settings_item_unavailable", "Inspect the requested item in the active Settings menu.")
    await tab.click(state["point"])

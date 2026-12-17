from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from uuid import uuid4

from acumatica_contract import OperationError


DOM_TEXT_INPUT = Path(__file__).with_name("dom").joinpath("text_input.js").read_text(encoding="utf-8")


@asynccontextmanager
async def focus_scope(tab, target, observe):
    """Activate the intended CDP target for this gesture and restore its normal focus behavior."""
    async with getattr(tab, "input_lock", None) or nullcontext():
        emulated = False
        try:
            if target.get("foreground") is False:
                await tab.command("Page.bringToFront")
                target = await observe()
                if target.get("foreground") is False and getattr(tab, "focus_emulated", False):
                    # With focus emulated, focus that left the page (Tab past its last control) leaves the page
                    # with no focused frame, and emulation does not restore it. The window's own focus() does.
                    await tab.evaluate_page("window.focus()")
                    target = await observe()
                elif target.get("foreground") is False:
                    try:
                        await tab.command("Emulation.setFocusEmulationEnabled", {"enabled": True})
                    except OperationError:
                        pass
                    else:
                        emulated = True
                        target = await observe()
            yield target
        finally:
            if emulated:
                try:
                    await tab.command("Emulation.setFocusEmulationEnabled", {"enabled": False})
                except OperationError:
                    pass


async def enter_text(tab, target, value, observe, receipt, *, check_ready, error_code, commit=False,
                     masked=False, finish_key=None, modifiers=0):
    """Keep focus validation, native delivery, and optional commit in one input sequence."""
    identity = target.get("identity")
    async with focus_scope(tab, target, observe) as target:
        for attempt in range(2):
            current = await observe() if attempt else target
            check_ready(current)
            point, editor_ref = current.get("point"), current.get("editor_ref")
            if not editor_ref or current.get("identity") != identity or current.get("foreground") is False:
                break
            # An editor that already owns focus needs no click. Some composed editors cover their input with a
            # wrapper whose mousedown opens a selector instead.
            if not current.get("focused"):
                if not point:
                    break
                await tab.click(point)
            check = {"editor_ref": editor_ref}
            current = await observe(check)
            check_ready(current)
            if not current.get("focused"):
                continue
            token = uuid4().hex
            current = await observe({**check, "arm": token, "masked": masked, "finish_key": finish_key})
            check_ready(current)
            if not current.get("armed"):
                continue
            sent = False
            result = {}
            try:
                await tab.key("a", modifiers=2)
                focused = await observe(check)
                check_ready(focused)
                if not focused.get("focused"):
                    continue
                await (tab.type_masked_date(value) if masked else tab.replace_text(value))
                sent = True
                if finish_key:
                    result = await receipt(token, keep=True)
                    if not delivered(result):
                        return False
                    await tab.key(finish_key, modifiers=modifiers)
            finally:
                try:
                    final = await receipt(token, commit=commit and sent)
                except OperationError:
                    final = {}
            if finish_key:
                return not final.get("blocked") and delivered(result)
            return delivered(final) and (not commit or final.get("committed", False))
    raise OperationError(error_code, "The intended editor did not retain focus. Inspect the same scope.",
                         **{key: current[key] for key in ("foreground",) if key in current})


def delivered(receipt):
    return bool(receipt.get("delivered") and receipt.get("focused") and not receipt.get("blocked"))

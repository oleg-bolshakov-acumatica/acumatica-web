"""Read and change the visible Acumatica shell context through its own controls."""

from datetime import date as Date
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from acumatica_contract import OperationError
from .shell import observe, open_settings_item, wait_for
from .sites import base_for, origin_for, parse_url


SETTINGS_TOOLS = {"about": "get_site_info(source=about)", "link": "inspect_shell(target=link)", "trace": "read_trace"}


def date_candidates(display):
    """An ambiguous numeric display is resolved by reopening the rendered calendar."""
    match = re.fullmatch(r"([0-9]{1,4})([./-])([0-9]{1,2})\2([0-9]{1,4})", display or "")
    if not match or (len(match[1]) == 4) == (len(match[4]) == 4):
        return set()
    first, middle, last = (int(match[i]) for i in (1, 3, 4))
    year, a, b = (first, middle, last) if len(match[1]) == 4 else (last, first, middle)
    result = set()
    for month, day in ((a, b), (b, a)):
        try:
            result.add(Date(year, month, day))
        except ValueError:
            pass
    return result


def observed_calendar(state):
    try:
        return Date(int(state["year"]["value"]), int(state["month"]["value"]) + 1, state["day"])
    except (KeyError, TypeError, ValueError):
        return None


def verified_link(value, base, screen):
    """Keep the verified screen route and any exact, already observed record keys."""
    try:
        parts = parse_url(value)
        route = parts.path[len(urlsplit(base).path):]
        if base_for(value) != base or not re.fullmatch(r"(?:\(W\(\d+\)\)/)?Main(?:\.aspx)?", route, re.I):
            return None
        params = parse_qsl(parts.query, max_num_fields=40)
    except ValueError:
        return None
    screens = [item for name, item in params if name.casefold() == "screenid"]
    if len(screens) != 1 or screens[0].upper() != screen["screen_id"]:
        return None
    query = [("ScreenId", screens[0].upper())]
    keys = (screen.get("record_ref") or {}).get("key", {})
    matched = []
    for name, expected in keys.items():
        basename = name.rsplit(".", 1)[-1]
        values = [(param, value) for param, value in params if param.casefold() in {basename.casefold(), name.casefold()}
                  and not re.search(r"token|password|session|signature|secret|credential", param, re.I)]
        if len(values) == 1 and values[0][1] == expected and expected != "<NEW>":
            matched.append(values[0])
    keyed = bool(keys and len({name.casefold() for name, _ in matched}) == len(keys))
    if keyed:
        query.extend(matched)
    canonical = urlsplit(base + route.rsplit("/", 1)[-1])
    return {"url": urlunsplit((*canonical[:3], urlencode(query), "")), "scope": "record" if keyed else "screen"}


class ShellContext:
    def __init__(self, modern):
        self.ui = modern

    @staticmethod
    async def read(tab, base, mode, **options):
        if tab.dialog:
            return {"blocked": True}
        return await observe(tab, base, origin_for(parse_url(base)), mode, **options)

    @staticmethod
    def shell_ref(screen, business_date):
        if screen.get("ref") and screen.get("screen_view_ref"):
            return {**screen["ref"], "screen_view_ref": screen["screen_view_ref"], "business_date": business_date}
        return None

    @staticmethod
    async def click(tab, point, name):
        if tab.dialog:
            raise OperationError("manual_dialog", "Resolve the current Chrome dialog before using the shell.")
        if not point:
            raise OperationError("shell_control_unavailable", f"The visible shell {name} is unavailable or covered.")
        await tab.click(point)

    async def inspect_shell(self, tab_id, target="context"):
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            base = await self.ui.current_base(tab)
            screen = await self.ui.snapshot(tab, base)
            header = await self.read(tab, base, "business_date")
            display = header.get("date")
            header_only = (screen["state"] == "screen_loading" and display and not header.get("blocked") and
                           target in {"context", "business_date", "organization"})
            if not header_only:
                self.ui.require_ready(screen, allow_dialog=target == "context")
            dates = date_candidates(display)
            result = {"state": "shell_observed", "tab_id": tab.id, "base_url": base, "screen_id": screen["screen_id"],
                      "context": screen["context"], "business_date": display,
                      "date_iso": next(iter(dates)).isoformat() if len(dates) == 1 else None,
                      "ref": None if screen.get("dialog") or screen.get("busy") else self.shell_ref(screen, display),
                      **({"screen_state": "screen_loading"} if header_only else {})}
            if target == "context" or (target == "business_date" and len(dates) == 1):
                return result
            async with tab.input_lock:
                await tab.command("Page.bringToFront")
                if target == "link":
                    result.update(await self.screen_link(tab, base, screen))
                elif target == "business_date":
                    current = await self.read(tab, base, "business_date")
                    if current.get("date") == display:
                        result.update(await self.inspect_calendar(tab, base, current))
                    else:
                        result.update(state="business_date_unconfirmed", business_date=current.get("date"), ref=None)
                else:
                    result.update(await self.inspect_popup(tab, base, target))
            return result

    async def inspect_calendar(self, tab, base, header):
        if not header.get("date") or header.get("open"):
            return {"state": "business_date_unconfirmed"}

        async def sample():
            return await self.read(tab, base, "business_date")

        try:
            opened = await self.open_calendar(tab, sample, header)
            selected = observed_calendar(opened) if opened["date"] == header["date"] else None
        finally:
            closed = await self.close_owned(tab, sample, "cancel")
        return {"state": "shell_observed" if selected else "business_date_unconfirmed",
                "date_iso": selected.isoformat() if selected else None, "popup_closed": closed}

    async def inspect_popup(self, tab, base, mode):
        async def sample():
            return await self.read(tab, base, mode, list=True)

        initial = await sample()
        owned = not initial.get("open")
        if owned:
            await self.click(tab, initial.get("opener"), mode)
        ready = "loaded" if mode == "organization" else "open"
        try:
            current = await wait_for(sample, lambda state: state.get(ready) or state.get("blocked"), 4)
            if not current or current.get("blocked"):
                result = {"state": "shell_menu_unconfirmed", "target": mode}
            elif mode == "organization":
                result = {"companies": current["companies"], "coverage": "filtered_tree" if current["filtered"] else "rendered_tree"}
            else:
                result = {"settings": [{**row, "tool": SETTINGS_TOOLS[row["name"].lower()]}
                                        if row["name"].lower() in SETTINGS_TOOLS else row for row in current["items"]]}
            if current and current.get("truncated"):
                result["truncated"] = True
        finally:
            if owned:
                closed = await self.close_owned(tab, sample, "opener" if mode == "organization" else "close")
        return {**result, **({"popup_closed": closed} if owned else {})}

    @staticmethod
    async def close_owned(tab, sample, control):
        try:
            seen = await wait_for(sample, lambda item: not item.get("open") or item.get(control), 1)
            if seen and seen.get("open") and seen.get(control) and not seen.get("blocked"):
                # Enter the frame at the verified control before dispatching its click.
                await tab.hover(seen[control])
                seen = await sample()
                if seen.get("open") and seen.get(control) and not seen.get("blocked"):
                    await tab.click(seen[control])
                    seen = await wait_for(sample, lambda item: not item.get("open"), 1)
            return bool(seen and not seen.get("open") and not seen.get("blocked"))
        except OperationError:
            # A context change or covering prompt can take ownership of the UI.
            return False

    async def screen_link(self, tab, base, screen):
        self.ui.check_command(tab.id, "link", aliases=("Get Link",))
        await open_settings_item(tab, base, origin_for(parse_url(base)), "link")

        async def sample():
            return await self.read(tab, base, "screen_link")

        try:
            state = await wait_for(sample, lambda item: item.get("link") or item.get("blocked"), 3)
            link = verified_link(state.get("link"), base, screen) if state and not state.get("blocked") else None
        finally:
            current = await sample()
            closed = False
            if current.get("open") and current.get("focused") and not current.get("blocked"):
                await tab.key("Escape")
                after = await wait_for(sample, lambda item: not item.get("open"), 1)
                closed = bool(after and not after.get("blocked"))
            if not closed:
                closed = await self.close_owned(tab, sample, "close")
        result = {"state": "link_observed", "link": link} if link else {"state": "screen_link_unconfirmed"}
        return {**result, "dialog_closed": closed}

    async def verify_change(self, tab, base, reference, command):
        self.ui.check_command(tab.id, command, "shell", tab=tab)
        screen = await self.ui.snapshot(tab, base, track_operation=True)
        self.ui.require_ready(screen)
        header = await self.read(tab, base, "business_date")
        if self.shell_ref(screen, header.get("date")) != reference:
            raise OperationError("stale_reference", "Read the current shell context with inspect_shell before making a change.")
        if screen.get("dirty") is not False:
            raise OperationError("unsaved_changes", "Verify a clean screen before changing the Acumatica shell context.")
        if (screen.get("busy") or self.ui.pending_client_work(tab, screen) or any(
                item.get("status") == "in_progress" for item in (screen.get("operation") or {}).get("observations", []))):
            raise OperationError("busy", "Wait for the current screen work to finish before changing its context.")
        return screen

    @staticmethod
    def invalidate_references(tab):
        tab.context_revision += 1
        tab.draft = tab.lookup = tab.record_link = None
        tab.tracked_edits = tab.observed_dirty = None
        tab.last_verified_screen = tab.last_verified_record = None
        tab.action_navigation = tab.unconfirmed_action = None
        tab.active_filters.clear()

    async def changed_result(self, tab, base, before, state, **observed):
        def reloaded(item):
            return bool(item.get("screen_view_ref") and item["screen_view_ref"] != before["screen_view_ref"])

        after, settled = await self.ui.wait(lambda: self.ui.snapshot(tab, base), lambda item:
            reloaded(item) and item["state"] == "ready" and not item.get("busy") and
            not item.get("dialog") and item.get("ref") is not None and not tab.network, seconds=10)
        tab.site = None
        if settled:
            effective = (await self.read(tab, base, "business_date")).get("date")
            if state == "business_date_updated" and effective != observed.get("business_date"):
                return {"tab_id": tab.id, "state": "business_date_unconfirmed", "outcome": "unknown",
                        "business_date": effective, "reinspect_screen": True}
            observed["business_date"] = effective
        final_screen = after or before
        ref = self.shell_ref(final_screen, observed.get("business_date")) if settled else None
        return {"tab_id": tab.id, "state": state if ref else "shell_screen_settling",
                **({"shell_state": state} if not ref else {}), "screen_reload_observed": reloaded(after or {}),
                "screen_id": final_screen.get("screen_id") or before["screen_id"], "context": final_screen.get("context"),
                "ref": ref, "reinspect_screen": True, "parameters_may_reset": True, **observed}

    async def set_business_date(self, tab_id, shell_ref, date: str):
        try:
            wanted = Date.fromisoformat(date)
        except ValueError as error:
            raise OperationError("invalid_business_date", "Supply a valid Business Date in YYYY-MM-DD format.") from error
        tab = self.ui.tab(tab_id)
        async with tab.lock, tab.input_lock:
            base = await self.ui.current_base(tab)
            before = await self.verify_change(tab, base, shell_ref, "set_business_date")
            await tab.command("Page.bringToFront")
            await tab.observe_network()

            async def sample():
                return await self.read(tab, base, "business_date", day=wanted.day)

            initial = await sample()
            if initial.get("open"):
                raise OperationError("shell_menu_already_open", "Close the existing Business Date calendar before changing it.")
            if not initial.get("date"):
                raise OperationError("shell_control_unavailable", "The current Business Date could not be read from the header.")
            committed = False
            try:
                current = await self.open_calendar(tab, sample, initial)
                if observed_calendar(current) == wanted:
                    return {"tab_id": tab.id, "state": "unchanged", "business_date": initial["date"],
                            "date_iso": wanted.isoformat(), "ref": shell_ref}
                await self.select_calendar_date(tab, sample, current, wanted)
                await self.verify_change(tab, base, shell_ref, "set_business_date")
                current = await sample()
                if observed_calendar(current) != wanted or not current.get("apply"):
                    raise OperationError("calendar_selection_unconfirmed", "The desired calendar day and its OK control could not be verified.")
                self.invalidate_references(tab)
                committed = True
                await tab.click(current["apply"])
            except OperationError as error:
                if committed:
                    tab.site = None
                    raise OperationError.from_details({**error.details, "outcome": "unknown"}) from error
                raise
            finally:
                if not committed:
                    await self.close_owned(tab, sample, "cancel")

            updated = await wait_for(sample, lambda item: item.get("blocked") or
                                     (not item.get("open") and item.get("date") and item["date"] != initial["date"]), 5)
            if updated and not updated.get("blocked"):
                displayed = updated["date"]
                candidates = date_candidates(displayed)
                if not candidates or (wanted in candidates and len(candidates) > 1):
                    try:
                        verified = observed_calendar(await self.open_calendar(tab, sample, updated)) == wanted
                    except OperationError:
                        verified = False
                    finally:
                        await self.close_owned(tab, sample, "cancel")
                else:
                    verified = candidates == {wanted}
                if verified:
                    return await self.changed_result(tab, base, before, "business_date_updated",
                                                     business_date=displayed, date_iso=wanted.isoformat())
            tab.site = None
            return {"tab_id": tab.id, "state": "business_date_unconfirmed", "outcome": "unknown",
                    "business_date": (updated or {}).get("date"), "reinspect_screen": True}

    async def open_calendar(self, tab, sample, state):
        if state.get("user_menu"):
            await self.click(tab, state["user_menu"], "user menu")
            state = await wait_for(sample, lambda item: item.get("opener") or item.get("blocked"), 2) or {}
        await self.click(tab, state.get("opener"), "Business Date")
        current = await wait_for(sample, lambda item: observed_calendar(item) or item.get("blocked"), 2)
        if not current or current.get("blocked"):
            raise OperationError("calendar_unavailable", "The Business Date calendar did not expose a selected day.")
        return current

    async def select_calendar_date(self, tab, sample, state, wanted):
        state = await self.calendar_option(tab, sample, state, "year", wanted.year)
        state = await self.calendar_option(tab, sample, state, "month", wanted.month - 1)
        if observed_calendar(state) != wanted:
            await self.click(tab, state.get("day_point"), "calendar day")
            if not await wait_for(sample, lambda item: observed_calendar(item) == wanted, 2):
                raise OperationError("calendar_selection_unconfirmed", "The calendar did not select the requested day.")

    async def calendar_option(self, tab, sample, state, control, wanted):
        # The application's year options recenter after every selection, including Home and End.
        for _ in range(32):
            field = state.get(control) or {}
            options = [int(value) for value in field.get("options", ()) if value and re.fullmatch(r"[0-9]{1,4}", value)]
            current = next((value for value in options if str(value) == field.get("value")), None)
            if current == wanted:
                return state
            if current is None or options != sorted(set(options)):
                break
            if not field.get("focused"):
                await self.click(tab, field.get("point"), f"calendar {control}")
                state = await sample()
                if not (state.get(control) or {}).get("focused"):
                    raise OperationError("choice_focus_unconfirmed", f"The calendar {control} did not retain focus.")
                # Focusing through the tab order keeps the native select closed in Chrome.
                await tab.key("Tab")
                state = await sample()
                if not (state.get(control) or {}).get("focused"):
                    await tab.key("Tab", modifiers=8)
                    state = await sample()
                if not (state.get(control) or {}).get("focused"):
                    raise OperationError("choice_focus_unconfirmed", f"The calendar {control} did not retain keyboard focus.")
                continue
            higher = wanted > current
            end = options[-1] if higher else options[0]
            if min(current, wanted) <= end <= max(current, wanted) and end != current:
                expected, key = end, "End" if higher else "Home"
            else:
                index = options.index(current) + (1 if higher else -1)
                if not 0 <= index < len(options):
                    break
                expected, key = options[index], "ArrowDown" if higher else "ArrowUp"
            await tab.key(key)
            state = await wait_for(sample, lambda item: (item.get(control) or {}).get("value") == str(expected), 2)
            if not state:
                raise OperationError("calendar_option_unconfirmed", f"The calendar did not apply the chosen {control}.")
        raise OperationError("calendar_option_unavailable", f"The requested {control} could not be reached in the visible calendar.")

    async def select_organization(self, tab_id, shell_ref, company, branch=None):
        tab = self.ui.tab(tab_id)
        async with tab.lock, tab.input_lock:
            base = await self.ui.current_base(tab)
            before = await self.verify_change(tab, base, shell_ref, "select_organization")
            await tab.command("Page.bringToFront")
            await tab.observe_network()

            async def sample():
                return await self.read(tab, base, "organization", company=company, branch=branch)

            initial = await sample()
            owned = not initial.get("open")
            committed = False
            if owned:
                await self.click(tab, initial.get("opener"), "organization selector")
            try:
                current = await wait_for(sample, lambda item: item.get("loaded") or item.get("blocked"), 4) or {}
                self.require_organization_choice(current)
                target = current["choice"]
                if target["selected"] and self.organization_matches(current, target):
                    return {"tab_id": tab.id, "state": "unchanged", "context": before["context"], "ref": shell_ref}
                await self.verify_change(tab, base, shell_ref, "select_organization")
                current = await sample()
                self.require_organization_choice(current)
                if current["choice"] != target or not current.get("choice_point"):
                    raise OperationError("organization_unconfirmed", "The intended company and branch changed before input.")
                self.invalidate_references(tab)
                committed = True
                await tab.click(current["choice_point"])
            except OperationError as error:
                if committed:
                    tab.site = None
                    raise OperationError.from_details({**error.details, "outcome": "unknown"}) from error
                raise
            finally:
                if owned and not committed:
                    await self.close_owned(tab, sample, "opener")

            updated = await wait_for(sample, lambda item: item.get("blocked") or
                                     (not item.get("open") and self.organization_matches(item, target)), 10)
            if updated and not updated.get("blocked"):
                business_date = (await self.read(tab, base, "business_date")).get("date")
                return await self.changed_result(tab, base, before, "organization_selected", business_date=business_date)
            tab.site = None
            return {"tab_id": tab.id, "state": "organization_unconfirmed", "outcome": "unknown", "reinspect_screen": True}

    @staticmethod
    def require_organization_choice(state):
        if state.get("blocked"):
            raise OperationError("manual_dialog", "Resolve the dialog before switching organization.")
        if state.get("branch_required"):
            raise OperationError("organization_branch_required", "Supply an exact branch for this company from the organization tree.")
        if state.get("candidates", 0) > 1:
            raise OperationError("ambiguous_control", "The rendered organization tree contains more than one exact match.")
        if not state.get("choice", {}).get("enabled"):
            raise OperationError("organization_unavailable", "Inspect the organization tree and choose an available company and branch.")

    @staticmethod
    def organization_matches(state, choice):
        return state.get("company") == choice["company"] and state.get("branch") == choice["name"]

import asyncio
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import re
from time import perf_counter
from urllib.parse import urlsplit

from acumatica_contract import OperationError, json_bytes
from . import metrics
from .modern import compact
from .shell import open_settings_item, wait_for
from .sites import origin_for, parse_url


DOM = Path(__file__).with_name("dom")
STATUS = (DOM / "operation.js").read_text(encoding="utf-8")
TRACE = (DOM / "trace.js").read_text(encoding="utf-8")
TRACE_PATH = re.compile(r"(?:\(W\(\d+\)\)/)?(?:Scripts/Trace/index\.html|Frames/Trace\.aspx)", re.I)
AUTH = re.compile(r"(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")
HEADER = re.compile(r"(?im)^\s*(?:authorization|proxy-authorization|cookie|set-cookie):[^\r\n]*")
CREDENTIAL = re.compile(
    r"""(?ix)\b(password|secret|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|session[_ -]?id|
    authorization|cookie)\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;]+)""")
URL_QUERY = re.compile(r"(https?://[^\s?#<>]+)\?[^\s<>]+", re.I)
SQL = re.compile(r"(?:^|\n)\s*(?:SELECT\b.*?\bFROM\b|INSERT\s+INTO\b|UPDATE\s+\[?\w+\]?\s+SET\b|DELETE\s+FROM\b)",
                 re.I | re.S)


def redact(message):
    if not isinstance(message, str):
        return None
    if SQL.search(message):
        return "[SQL omitted]"
    message = HEADER.sub("[header omitted]", message)
    message = AUTH.sub("[authorization omitted]", message)
    message = CREDENTIAL.sub(r"\1=[redacted]", message)
    return URL_QUERY.sub(r"\1?[redacted]", message).strip()[:1000]


def trace_url(url, base):
    parts = urlsplit(url)
    root = urlsplit(base)
    return (parts.scheme in {"http", "https"} and parts.hostname and origin_for(parts) == origin_for(root)
            and parts.path.startswith(root.path) and TRACE_PATH.fullmatch(parts.path[len(root.path):]))


def status_signature(data):
    return [data["state"], data.get("screen_id"),
            [{key: value for key, value in entry.items() if key != "elapsed"}
             for entry in data.get("observations", [])]]

async def sample_operation(tab, base, origin):
    if tab.dialog:
        return {"state": "manual_dialog"}
    return await tab.evaluate(f"({STATUS})({json_bytes(base).decode()})", origin=origin)


def describe_operation(data, epoch):
    output = {**data, "observations": [{**entry, "message": redact(entry.get("message"))}
                                      for entry in data.get("observations", [])]}
    signature = [epoch, *status_signature(output)]
    return {**output, "observation_id": sha256(json_bytes(signature)).hexdigest()[:24]}


class Diagnostics:
    def __init__(self, modern):
        self.ui = modern

    async def get_operation_status(self, tab_id, after=None, wait_ms=0):
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            base = await self.ui.current_base(tab)
            epoch = tab.navigation_epoch
        origin = origin_for(parse_url(base))

        async def sample():
            async with tab.lock:
                if tab.navigation_epoch != epoch:
                    return {"state": "screen_changed"}
                return await sample_operation(tab, base, origin)

        first = await sample()
        screen = first.get("screen_id")

        def summarize(data):
            if screen and data.get("screen_id") not in (None, screen):
                data = {"state": "screen_changed", "screen_id": data["screen_id"]}
            return describe_operation(data, epoch)

        result = summarize(first)
        if after == result["observation_id"] and wait_ms and first["state"] in ("observed", "no_observation"):
            result = await self.wait_for_status(tab, base, origin, epoch, first, summarize, sample, wait_ms)
        navigation = {}
        if getattr(tab, "action_navigation", None):
            async with tab.lock:
                navigation = await self.ui.action_navigation(tab, base, result.get("screen_id"), check_source=True)
                if not any(item.get("status") == "in_progress" for item in result.get("observations", ())):
                    navigation.update(await self.ui.action_destination(tab, base))
        return {**result, **navigation, "tab_id": tab_id, "observation_changed": result["observation_id"] != after,
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "correlation": "visible_ui_only"}

    async def wait_for_status(self, tab, base, origin, epoch, first, summarize, sample, wait_ms):
        start = perf_counter()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_ms / 1000
        current = first
        observed = summarize(first)["observation_id"]
        while (remaining := deadline - loop.time()) > 0:
            if tab.navigation_epoch != epoch or tab.dialog:
                return summarize(await sample())
            watch = {"before": status_signature(current), "ms": max(1, int(remaining * 1000))}
            args = json_bytes(base).decode() + ", " + json_bytes(watch).decode()
            # Keep the originating tab available for actions during the browser's read-only wait.
            request = asyncio.create_task(tab.evaluate(f"({STATUS})({args})", origin=origin))
            changed = asyncio.create_task(tab.lifecycle.wait())
            try:
                done, _ = await asyncio.wait((request, changed), timeout=remaining + 0.1,
                                             return_when=asyncio.FIRST_COMPLETED)
                if changed in done:
                    reply = {"snapshot": await sample(), "wake": "lifecycle"}
                else:
                    reply = request.result() if request in done else None
            except OperationError as error:
                if error.details["code"] not in {"page_evaluation_failed", "cdp_command_failed", "chrome_timeout"}:
                    raise
                reply = None
            finally:
                request.cancel()
                changed.cancel()
                await asyncio.gather(request, changed, return_exceptions=True)
            if not reply or reply.get("wake") == "unavailable":
                metrics.add("status_observer_fallbacks")
                metrics.elapsed("status_observer_ms", start)
                return await self.poll_status(sample, summarize, observed, deadline, current)
            current = reply["snapshot"]
            result = summarize(current)
            if result["observation_id"] != observed or reply["wake"] == "deadline":
                metrics.elapsed("status_observer_ms", start)
                metrics.add("status_" + reply["wake"])
                return result
        metrics.elapsed("status_observer_ms", start)
        return summarize(current)

    @staticmethod
    async def poll_status(sample, summarize, observed, deadline, current):
        last = summarize(current)

        async def read():
            nonlocal last
            last = summarize(await sample())
            return last

        remaining = max(0, deadline - asyncio.get_running_loop().time())
        try:
            async with asyncio.timeout(max(0.25, remaining)):
                return await wait_for(read, lambda data: data["observation_id"] != observed, remaining) or last
        except TimeoutError:
            return last

    async def diagnose_screen(self, tab_id, include_trace=False, trace_limit=8):
        """Evidence for a screen problem: context, errors, dialog, operation state, versions, and optional Trace."""
        screen = await self.ui.inspect_screen(tab_id, {"kind": "actions", "limit": 1})
        output = {"tab_id": tab_id, "state": "diagnosed", "screen": compact(screen),
                  "errors": screen.get("errors", []), "dialog_detail": screen.get("dialog_detail")}
        output.update({name: screen[name] for name in ("overlays", "layout", "validation_coverage", "validation_truncated")
                       if name in screen})
        if screen.get("warnings"):
            output["warnings"] = screen["warnings"]
        tab = self.ui.tab(tab_id)
        read_only = self.ui.profile == "read_only" or tab.target_id in tab.browser.read_only_targets
        output.update(action_policy_profile=self.ui.profile, tab_mode="read_only" if read_only else "write_enabled")
        work = self.ui.pending_client_work(tab, screen)
        if work:
            output["pending_client_work"] = work
        if getattr(tab, "client_errors", None):
            output["client_errors"] = list(tab.client_errors)
        sections = {"operation": lambda: self.get_operation_status(tab_id),
                    "versions": lambda: self.ui.sites.get_site_info(tab_id)}
        if include_trace:
            sections["trace"] = lambda: self.read_trace(tab_id, limit=trace_limit)
        for name, call in sections.items():
            try:
                output[name] = await call()
            except OperationError as error:
                output[name] = {"state": error.details["code"]}
        if isinstance(output.get("operation"), dict):
            for noise in ("tab_id", "checked_at", "correlation"):
                output["operation"].pop(noise, None)
        return output

    async def trace_sample(self, tab, base, origin, **options):
        args = {"base": base, **options}
        return await tab.evaluate(f"({TRACE})({json_bytes(args).decode()})", origin=origin)

    async def read_trace(self, tab_id, limit=8, severity="problems", include_stack=False, request_index=0):
        tab = self.ui.tab(tab_id)
        async with tab.lock:
            site = await self.ui.sites.probe(tab, "", current=True)
            if not site or site["login_state"] != "signed_in":
                raise OperationError("trace_unavailable", "Open the signed-in source screen before reading Trace.")
            base, screen = site["base_url"], site["screen_id"]
            origin = origin_for(parse_url(base))
            seen = {target.target_id for target, _ in await tab.browser.targets()}
            await open_settings_item(tab, base, origin, "trace")

            async def find():
                targets = await tab.browser.targets()
                matches = [(target, url) for target, url in targets if trace_url(url, base) and
                           (target is tab or target.target_id not in seen and target.opener_id == tab.target_id)]
                if len(matches) > 1:
                    raise OperationError("trace_ambiguous", "Several possible Trace views opened. Inspect the source tab.")
                if matches:
                    return matches[0][0]
                embedded = await self.trace_sample(tab, base, origin, screen=screen, limit=1, severity=severity,
                                                   request_index=request_index)
                return tab if embedded["state"] != "trace_context_changed" else None

            child = await wait_for(find, bool, 4)
            if child is None:
                return {"tab_id": tab_id, "screen_id": screen, "state": "trace_unconfirmed"}
            try:
                result = await self.trace_entries(child, base, origin, screen, limit, severity, include_stack,
                                                  request_index)
                return {**result, "tab_id": tab_id, "screen_id": screen,
                        "trace_context": "originating_tab" if child is tab else "verified_opener"}
            finally:
                if child is not tab:
                    try:
                        await tab.browser.cdp.call("Target.closeTarget", {"targetId": child.target_id})
                    except OperationError:
                        pass

    async def trace_entries(self, tab, base, origin, screen, limit, severity, include_stack, request_index):
        async def read():
            return await self.trace_sample(tab, base, origin, screen=screen, limit=limit, severity=severity,
                                           include_stack=include_stack, request_index=request_index)

        data = await wait_for(read, lambda item: item["state"] != "trace_loading", 5)
        if data and data.get("incident_point"):
            previous = data
            await tab.click(data["incident_point"])
            data = await wait_for(read, lambda item: item["state"] != "trace_loading" and
                                  not item.get("incident_point") and
                                  item.get("detail_marker") != previous["detail_marker"], 4)
            if not data:
                data = {"state": "trace_details_unconfirmed", "entries": [], "requests": previous.get("requests", [])}
        if data and data.get("expand_point"):
            await tab.click(data["expand_point"])
            data = await wait_for(read, lambda item: item["state"] != "trace_loading" and
                                  not item.get("expand_point"), 2)
        if not data:
            return {"state": "trace_unconfirmed", "entries": []}
        for item in data.get("entries", []):
            item["message"] = redact(item.get("message"))
            item["kind"] = redact(item.get("kind"))
        for item in data.get("requests", []):
            item["command"] = redact(item.get("command"))
        data.pop("incident_point", None)
        data.pop("expand_point", None)
        data.pop("detail_marker", None)
        return data

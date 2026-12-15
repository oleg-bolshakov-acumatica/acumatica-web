import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from time import perf_counter
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
from weakref import WeakValueDictionary

from acumatica_contract import OperationError
from . import metrics
from .shell import observe, open_settings_item, wait_for
from .text_input import enter_text


DOM = Path(__file__).with_name("dom")
CONTEXT_SCRIPT = (DOM / "context.js").read_text(encoding="utf-8")
PROBE = (DOM / "probe.js").read_text(encoding="utf-8").replace("__ACUMATICA_CONTEXT__", CONTEXT_SCRIPT)
VERSIONS = (DOM / "versions.js").read_text(encoding="utf-8")
HELP_DOCUMENT = (DOM / "help_document.js").read_text(encoding="utf-8")
ROUTE = re.compile(r"/(?:frames/(?:login|default)\.aspx|main(?:\.aspx)?|pages/[a-z]{2}/[^/]+\.aspx)(?:/|$)", re.I)
WINDOW = re.compile(r"/\(W\(\d+\)\)$", re.I)
SCREEN = re.compile(r"[A-Z]{2}\d{4}[A-Z0-9]{2}", re.I)
PUBLIC_HELP = {"beacon.acumatica.com", "help.acumatica.com", "docs.acumatica.com"}


def parse_url(value):
    if not value or re.search(r"[\\\x00-\x20\x7f]", value):
        raise ValueError("Invalid URL.")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise ValueError("Expected an HTTP or HTTPS URL without user information.")
    if "%" in parts.hostname or parts.port == 0:
        raise ValueError("Invalid URL hostname or port.")
    return parts


def origin_for(parts):
    host = parts.hostname.encode("idna").decode("ascii")
    if ":" in host:
        host = f"[{host}]"
    default_port = 443 if parts.scheme == "https" else 80
    authority = f"{host}:{parts.port}" if parts.port and parts.port != default_port else host
    return f"{parts.scheme}://{authority}"


def base_for(url, configured=()):
    parts = parse_url(url)
    origin = origin_for(parts)
    path = parts.path or "/"
    preferred = next((base for base in configured if (origin + path.rstrip("/") + "/").startswith(base)), None)
    route = ROUTE.search(path)
    if route:
        detected = origin + WINDOW.sub("", path[:route.start()]) + "/"
        return preferred if preferred and len(preferred) > len(detected) else detected
    return preferred


def screen_id(value):
    return value.upper() if isinstance(value, str) and SCREEN.fullmatch(value) else None


def help_url(value, base):
    try:
        parts = parse_url(value)
    except ValueError:
        return None
    same_site = origin_for(parts) == origin_for(parse_url(base)) and parts.path.startswith(urlsplit(base).path)
    params = parse_qsl(parts.query[:2000], keep_blank_values=True)
    screens = [item.lower() for name, item in params if name.lower() == "screenid"]
    pages = [item for name, item in params if name.lower() == "pageid"]
    wiki_screen = screens == ["showwiki"]
    wiki_main = (wiki_screen and len(pages) == 1 and re.fullmatch(r"[a-zA-Z0-9_~-]{1,128}", pages[0]) and
                 re.search(r"/Main(?:\.aspx)?$", parts.path, re.I))
    if not ((same_site and (wiki_main or re.search(r"/(?:wiki|help)(?:/|[^/]*\.aspx$|$)", parts.path, re.I))) or
            (parts.scheme == "https" and parts.hostname in PUBLIC_HELP)):
        return None
    query = [(name, item) for name, item in params
             if (name.lower() in {"pageid", "wikiname", "contentid", "section"} and
                 re.fullmatch(r"[a-zA-Z0-9_~-]{1,128}", item)) or (name.lower() == "screenid" and wiki_screen)]
    anchor = parts.fragment if re.fullmatch(r"[a-zA-Z0-9_~-]{1,120}", parts.fragment) else ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), anchor))


def version_value(value):
    if type(value) is int or (isinstance(value, str) and 0 < len(value) <= 128 and value.strip()):
        return value
    return None


def metadata(entity, about=None):
    version = entity.get("version")
    version = version if isinstance(version, dict) else {}
    checked = datetime.now(timezone.utc).isoformat()
    build = version_value(version.get("acumaticaBuildVersion"))
    database = version_value(version.get("databaseVersion"))
    reason = entity.get("reason", "entity_missing_version_field")
    return {
        "application_build": {"value": build if build is not None else about,
                              "source": "entity" if build is not None else "about" if about else None,
                              "checked_at": checked, "unknown_reason": None if build is not None or about else reason},
        "database_version": {"value": database, "source": "entity" if database is not None else None,
                             "checked_at": checked, "unknown_reason": None if database is not None else reason},
    }


class Sites:
    def __init__(self, browsers, config):
        self.browsers = browsers
        policy = config.data.get("action_policy", {})
        self.action_profile = policy.get("profile", "full") if isinstance(policy, dict) else "full"
        self.configured = self._configured(config.data.get("site_base_urls", []))
        self.cached = OrderedDict()
        self.refresh_locks = WeakValueDictionary()

    @staticmethod
    def _configured(urls):
        if not isinstance(urls, list) or not all(isinstance(url, str) for url in urls):
            raise ValueError("site_base_urls must be a list of HTTP or HTTPS base URLs.")
        values = set()
        for url in urls:
            parts = parse_url(url)
            if parts.query or parts.fragment or ROUTE.search(parts.path):
                raise ValueError("Configure site base URLs rather than login or screen URLs.")
            values.add(origin_for(parts) + (parts.path or "/").rstrip("/") + "/")
        return sorted(values, key=len, reverse=True)

    async def probe(self, tab, candidate_url, *, current=False):
        related_base = getattr(tab, "related_base", None)
        bases = [*self.configured, *([related_base] if related_base else [])]
        try:
            candidate = base_for(candidate_url, bases)
        except ValueError:
            candidate = None
        if not candidate and not current:
            return None
        result = await tab.evaluate(PROBE)
        if not isinstance(result, dict):
            return None
        actual = result.get("url", "")
        try:
            base = base_for(actual, bases)
            parts = parse_url(actual)
        except ValueError:
            return None
        if not result.get("product") or base is None:
            return None
        query = parse_qs(parts.query, max_num_fields=100) if parts.query.count("&") < 100 else {}
        by_query = next((values[0] for name, values in query.items() if name.lower() == "screenid"), None)
        by_path = parts.path.rsplit("/", 1)[-1].split(".")[0]
        tab.url = actual
        tab.site = {
            "tab_id": tab.id, "browser_id": tab.browser.id, "base_url": base,
            "screen_id": screen_id(result.get("screen_id")) or screen_id(by_query) or screen_id(by_path),
            "login_state": result.get("login_state", "unknown"),
            **{name: result.get(name) for name in ("tenant", "company", "branch")},
        }
        return tab.site

    def with_cached(self, site):
        versions = self.cached.get(site["base_url"])
        return ({**site, "application_build": versions["application_build"],
                 "database_version": versions["database_version"]} if versions is not None else site)

    async def list_sites(self, retry_chrome=False):
        browsers = await self.browsers.connected(retry_confirmation=retry_chrome)

        async def inventory(browser):
            try:
                targets = await browser.targets()
            except OperationError:
                return [], 1
            found = []
            skipped = 0
            for tab, url in targets:
                async with tab.lock:
                    try:
                        if tab.url != url or tab.site is None:
                            tab.site = await self.probe(tab, url)
                        if tab.site:
                            read_only = self.action_profile == "read_only" or tab.target_id in getattr(
                                browser, "read_only_targets", ())
                            found.append({**self.with_cached(tab.site), "action_policy_profile": self.action_profile,
                                          "tab_mode": "read_only" if read_only else "write_enabled",
                                          **({"pending_ui": "dialog_reply_pending"}
                                             if getattr(tab, "pending_dialog_reply", None) else {})})
                    except OperationError:
                        skipped += 1
            return found, skipped

        results = await asyncio.gather(*(inventory(browser) for browser in browsers))
        return {"chrome": self.browsers.status(), "sites": [site for found, _ in results for site in found],
                "inventory_errors": sum(skipped for _, skipped in results)}

    async def open_site(self, url):
        try:
            parts = parse_url(url)
        except ValueError as error:
            raise OperationError("invalid_url", "Supply an absolute HTTP or HTTPS URL without credentials.") from error
        start = perf_counter()
        browser = await self.browsers.for_open()
        metrics.elapsed("chrome_availability_ms", start)
        tab = await browser.open_tab(url)
        async with tab.lock:
            start = perf_counter()
            site = await wait_for(lambda: self.probe(tab, url, current=True), bool, 2)
            metrics.elapsed("site_recognition_ms", start)
            if site:
                return self.with_cached(site)
        return {"tab_id": tab.id, "browser_id": browser.id, "base_url": None, "login_state": "unknown",
                "state": "site_unconfirmed", "origin": origin_for(parts),
                "hint": "Keep this tab and check its login or signed-in state after the first page loads."}

    async def about(self, tab, base, origin):
        existing = await observe(tab, base, origin, "about")
        if existing.get("build"):
            return version_value(existing["build"])
        scratch = await tab.browser.open_tab(tab.url)
        try:
            await scratch.command("Page.bringToFront")
            async def context():
                return await self.probe(scratch, "", current=True)

            site = await wait_for(context, lambda item: item and item["login_state"] == "signed_in" and
                                  item["base_url"] == base and item["tenant"] == tab.site["tenant"], 4)
            if not site:
                return None
            await open_settings_item(scratch, base, origin, "about", ready_seconds=15)

            async def read():
                return await observe(scratch, base, origin, "about")

            observed = await wait_for(read, lambda item: item.get("build"), 4)
            return version_value(observed["build"]) if observed else None
        finally:
            try:
                await tab.browser.cdp.call("Target.closeTarget", {"targetId": scratch.target_id})
            except OperationError:
                pass

    async def get_site_info(self, tab_id, refresh=False, source="auto"):
        tab = self.browsers.get_tab(tab_id)
        start = asyncio.get_running_loop().time()
        async with tab.lock:
            site = await self.probe(tab, "", current=True)
            if site is None:
                raise OperationError("site_unconfirmed", "Open a recognized Acumatica URL and wait for the page.")
            base = site["base_url"]
            if source == "auto" and not refresh and base in self.cached:
                return self.with_cached(site)
            origin = origin_for(parse_url(base))
            lock = self.refresh_locks.get(base)
            if lock is None:
                lock = asyncio.Lock()
                self.refresh_locks[base] = lock
            async with lock:
                cached = self.cached.get(base)
                if not cached or refresh and cached["_refreshed"] < start:
                    await self.refresh_versions(tab, site, origin, fallback_about=source == "auto")
                result = self.with_cached(site)
                if source == "about":
                    versions = self.cached[base]
                    build = versions.get("_about")
                    if build is None:
                        about = await self.try_about(tab, site, origin)
                        build = metadata({"reason": "about_unavailable"}, about)["application_build"]
                        if about is not None:
                            versions["_about"] = build
                    result["application_build"] = build
                    result["state"] = "observed" if build["value"] is not None else "about_unavailable"
                return result

    async def try_about(self, tab, site, origin):
        if site["login_state"] == "signed_in":
            try:
                return await self.about(tab, site["base_url"], origin)
            except OperationError as error:
                if error.details["code"] == "tab_site_changed":
                    raise
        return None

    async def refresh_versions(self, tab, site, origin, *, fallback_about):
        base = site["base_url"]
        expected_path = parse_url(tab.url).path or "/"
        start = perf_counter()
        metrics.add("version_probes")
        entity = await tab.evaluate(f"({VERSIONS})({json.dumps(base)}, {json.dumps(expected_path)})", origin=origin)
        metrics.elapsed("version_probe_ms", start)
        entity = entity if isinstance(entity, dict) else {"reason": "entity_unavailable"}
        if entity.get("reason") == "tab_site_changed":
            raise OperationError("tab_site_changed", "The tab navigated away from the verified site.")
        values = metadata(entity)
        if fallback_about and values["application_build"]["value"] is None:
            about = await self.try_about(tab, site, origin)
            if about is not None:
                values["application_build"] = metadata(entity, about)["application_build"]
                values["_about"] = values["application_build"]
        self.cached[base] = {**values, "_refreshed": asyncio.get_running_loop().time()}
        self.cached.move_to_end(base)
        if len(self.cached) > 256:
            self.cached.popitem(last=False)

    async def find_screen(self, tab_id, screen_id=None, query=None, open=False):
        """Search the shell by ScreenID or by caption. With open, click the one exact match and report its ScreenID."""
        wanted = (screen_id.replace(".", "") if screen_id else query.strip()).upper()
        subject = {"screen_id": wanted} if screen_id else {"query": query}
        tab = self.browsers.get_tab(tab_id)
        async with tab.lock:
            site = await self.probe(tab, "", current=True)
            if not site or site["login_state"] != "signed_in":
                raise OperationError("search_unavailable", "Open a signed-in Acumatica shell before searching.")
            if tab.dialog:
                raise OperationError("manual_dialog", "Resolve the current Chrome dialog first.")
            base = site["base_url"]
            origin = origin_for(parse_url(base))
            found = await observe(tab, base, origin, "search_input", screen=wanted)
            if not found.get("point"):
                return {"tab_id": tab_id, **subject, "state": found.get("state", "search_unavailable")}
            if found["has_value"]:
                return {"tab_id": tab_id, **subject, "state": "search_in_use"}
            if not await self.search_text(tab, base, origin, wanted, found, wanted):
                return {"tab_id": tab_id, **subject, "state": "search_unconfirmed", "outcome": "unknown"}

            async def read():
                return await observe(tab, base, origin, "search_results", screen=wanted, want_point=open,
                                     by_id=screen_id is not None)

            result = await wait_for(read, lambda item: item["state"] in {"observed", "not_found"}, 4)
            output = {"tab_id": tab_id, **subject, "state": "search_unconfirmed"}
            if not result:
                await self.clear_search(tab, base, origin, wanted)
                return output
            exact = result["exact_count"]
            if result["state"] == "not_found":
                state = "not_found"
            elif exact is None:
                state = "unverified"
            elif exact:
                state = "found" if exact == 1 else "ambiguous"
            else:
                state = "unverified" if screen_id else "candidate"
            matches = result["results"]
            reply = {**output, "state": state, "candidates": [{key: value for key, value in item.items()
                                                                if key != "point"} for item in matches],
                     "coverage": "visible_menu_results", "truncated": result["truncated"]}
            target = matches[0] if len(matches) == 1 else None
            if open and target and target.get("point") and state == "found":
                before = site.get("screen_id")
                expected = target.get("screen_id")
                if expected and expected == before:
                    await self.clear_search(tab, base, origin, wanted)
                    return {**reply, "state": "opened", "opened_screen_id": before}
                await tab.click(target["point"])
                landed = await wait_for(lambda: self.probe(tab, "", current=True),
                                        lambda item: bool(item) and item["base_url"] == base and
                                        item["login_state"] == "signed_in" and item.get("screen_id") not in (None, before), 15)
                verified = landed and (not expected or landed["screen_id"] == expected)
                return {**reply, "state": "opened" if verified else "open_unconfirmed",
                        "opened_screen_id": landed["screen_id"] if landed else None,
                        "hint": "Verify the screen with inspect_screen."}
            await self.clear_search(tab, base, origin, wanted)
            return reply

    async def clear_search(self, tab, base, origin, wanted):
        current = await observe(tab, base, origin, "search_input", screen=wanted)
        if current.get("own_query") and current.get("point"):
            try:
                await self.search_text(tab, base, origin, wanted, current, "", finish_key="Escape")
            except OperationError:
                # The search result remains valid even when its query cannot be cleared safely.
                pass

    @staticmethod
    async def search_text(tab, base, origin, wanted, target, value, *, finish_key=None):
        async def sample(text_check=None):
            return await observe(tab, base, origin, "search_input", screen=wanted, text_check=text_check)

        def verify(result):
            if result["state"] != "ready" or (result.get("has_value") if value else not result.get("own_query")):
                raise OperationError("search_focus_unconfirmed", "The shell search is no longer available for this input.")

        async def receipt(token, **options):
            return await observe(tab, base, origin, "text_guard_status", token=token, **options)

        return await enter_text(tab, target, value, sample, receipt, check_ready=verify,
                                error_code="search_focus_unconfirmed", finish_key=finish_key)

    async def get_screen_help(self, tab_id, topic=None, wait_ms=2500, close=False):
        tab = self.browsers.get_tab(tab_id)
        async with tab.lock:
            site = await self.probe(tab, "", current=True)
            if not site or site["login_state"] != "signed_in" or not site["screen_id"]:
                raise OperationError("help_context_unavailable", "Open the signed-in source screen before using its Help.")
            if tab.dialog:
                raise OperationError("manual_dialog", "Resolve the current Chrome dialog first.")
            base, screen = site["base_url"], site["screen_id"]
            origin = origin_for(parse_url(base))
            await tab.command("Page.bringToFront")

            async def read():
                return await observe(tab, base, origin, "help", screen=screen, topic=topic)

            output = {"tab_id": tab_id, "screen_id": screen}
            result = await read()
            if close:
                tab.help_request = None
                if result.get("close"):
                    await tab.click(result["close"])
                    closed = await wait_for(read, lambda item: item["state"] == "help_closed", .7)
                    return {**output, "state": "help_closed" if closed else "help_close_unconfirmed"}
                return {**output, "state": result["state"]}
            request = getattr(tab, "help_request", None)
            identity = (tab.navigation_epoch, screen, topic)
            if request and request["identity"] == identity and result["state"] != "section_observed":
                result = await self.follow_help(tab, base, read, request, wait_ms, topic)
            elif result["state"] in {"help_closed", "help_pending", "help_topic_found"}:
                seen = {child.target_id for child, _ in await tab.browser.targets()}
                target = result.get("topic_point") if result["state"] == "help_topic_found" else result.get("opener")
                request = {"identity": identity, "seen": seen, "before": result,
                           "topic_clicked": bool(result["state"] == "help_topic_found" and target)}
                if result["state"] != "help_pending" and target:
                    await tab.click(target)
                elif result["state"] == "help_closed":
                    return {**output, "state": "help_unavailable"}
                result = await self.follow_help(tab, base, read, request, wait_ms, topic)
            tab.help_request = request if result["state"] == "help_pending" else None
            return {**output, **{key: value for key, value in result.items()
                                 if key in {"state", "title", "sections", "excerpt", "url"}}}

    async def follow_help(self, tab, base, observe_help, request, wait_ms, topic):
        deadline = asyncio.get_running_loop().time() + wait_ms / 1000

        async def sample():
            result = await observe_help()
            state = result["state"]
            if state in {"section_observed", "screen_changed", "manual_dialog", "help_topic_ambiguous"}:
                return result
            if request["topic_clicked"]:
                if (result.get("title") and result.get("article_revision") and
                        result["article_revision"] != request["before"].get("article_revision")):
                    return {**result, "state": "help_opened"}
            else:
                if state in {"help_observed", "help_topic_unavailable"}:
                    return result
                if state == "help_topic_found" and result.get("topic_point"):
                    request.update(seen={child.target_id for child, _ in await tab.browser.targets()},
                                   before=result, topic_clicked=True)
                    await tab.click(result["topic_point"])
                    return None
            children = [(child, link) for child, url in await tab.browser.targets()
                        if child.opener_id == tab.target_id and child.target_id not in request["seen"]
                        and (link := help_url(url, base))]
            if len(children) == 1:
                remaining = max(.01, deadline - asyncio.get_running_loop().time())
                article = await self.read_help_document(*children[0], topic=topic, seconds=min(remaining, 3.5))
                return article if article["state"] != "help_pending" else None
            if len(children) > 1:
                return {"state": "help_targets_ambiguous"}
            return None

        observed = await wait_for(sample, bool, wait_ms / 1000)
        if observed:
            return observed
        url = help_url(request["before"].get("topic_url"), base)
        return {"state": "help_pending", **({"url": url} if url else {})}

    @staticmethod
    async def read_help_document(tab, url, *, topic, seconds=3.5):
        parts = parse_url(url)
        origin = origin_for(parts)
        args = f"{json.dumps(parts.path)}, {json.dumps(topic)}"

        async def sample():
            return await tab.evaluate(f"({HELP_DOCUMENT})({args})", origin=origin)

        try:
            data = await wait_for(sample, lambda item: item and item.get("title"), seconds)
        except OperationError:
            data = None
        return {"state": "help_opened" if data else "help_pending", "url": url, **(data or {})}

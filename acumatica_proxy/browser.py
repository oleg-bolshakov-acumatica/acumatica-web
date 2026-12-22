import asyncio
from contextlib import nullcontext
from collections import deque
import json
import logging
import os
from pathlib import Path
import re
import subprocess
from uuid import uuid4

from acumatica_contract import OperationError

from .cdp import CDP, WebSocket


LOG = logging.getLogger(__name__)
DEBUG_PATH = re.compile(r"/devtools/browser/[A-Za-z0-9._-]+")
SLOW_CDP_SECONDS = 1.0
KEY_CODES = {"Backspace": 8, "Tab": 9, "Enter": 13, "Escape": 27, "End": 35, "Home": 36,
             "ArrowUp": 38, "ArrowDown": 40}
APP_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Google" / "Chrome" / "User Data"
MANAGED_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AcumaticaSiteMCP" / "Chrome"


def debug_endpoint(profile):
    with (profile / "DevToolsActivePort").open(encoding="ascii") as file:
        lines = file.read(512).splitlines()
    if (len(lines) != 2 or not re.fullmatch(r"[0-9]{1,5}", lines[0])
            or not 1 <= int(lines[0]) <= 65535 or not DEBUG_PATH.fullmatch(lines[1])):
        raise ValueError("Invalid DevToolsActivePort.")
    return f"ws://127.0.0.1:{int(lines[0])}{lines[1]}"


def chrome_executable(config):
    configured = config.data.get("chrome_executable")
    if configured:
        return config.local_path(configured)
    roots = ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
    for key in roots:
        if root := os.environ.get(key):
            candidate = Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if candidate.is_file():
                return candidate
    raise OperationError("chrome_missing", "Install Chrome or set chrome_executable in the backend config.")


def chrome_preferences(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Invalid Chrome preference file.")
    return data


def disable_save_prompts(user_data):
    local_state = chrome_preferences(user_data / "Local State")
    directory = local_state.get("profile", {}).get("last_used", "Default")
    if not isinstance(directory, str) or not re.fullmatch(r"Default|Profile [0-9]+", directory):
        raise ValueError("The managed Chrome profile directory could not be established.")
    location = user_data / directory / "Preferences"
    if location.resolve().parent.parent != user_data:
        raise ValueError("The preferences are outside the managed Chrome data directory.")
    prefs = chrome_preferences(location)
    autofill = prefs.setdefault("autofill", {})
    if not isinstance(autofill, dict):
        raise ValueError("Invalid Chrome Autofill preferences.")
    if (prefs.get("credentials_enable_service") is False and autofill.get("profile_enabled") is False
            and autofill.get("credit_card_enabled") is False):
        return
    prefs["credentials_enable_service"] = False
    autofill.update(profile_enabled=False, credit_card_enabled=False)
    location.parent.mkdir(parents=True, exist_ok=True)
    temporary = location.with_name(f"Preferences.{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as file:
            json.dump(prefs, file, ensure_ascii=False, separators=(",", ":"))
        temporary.replace(location)
    finally:
        temporary.unlink(missing_ok=True)


class InputLock:
    """Keep cooperating tabs from interleaving one user's gestures."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.owner = None
        self.depth = 0

    async def __aenter__(self):
        task = asyncio.current_task()
        if self.owner is not task:
            await self.lock.acquire()
            self.owner = task
        self.depth += 1

    async def __aexit__(self, *_error):
        self.depth -= 1
        if not self.depth:
            self.owner = None
            self.lock.release()


class Tab:
    def __init__(self, browser, target_id):
        self.browser, self.target_id = browser, target_id
        self.id = uuid4().hex
        self.session = None
        self.focus_emulated = False
        self.lock = asyncio.Lock()
        self.url = None
        self.site = None
        self.opener_id = None
        self.related_base = None
        self.dialog = None
        self.dialog_sequence = 0
        self.last_verified_record = None
        self.last_verified_screen = None
        self.pending_row_delete = None
        self.pending_dialog_reply = None
        self.unconfirmed_action = None
        self.action_navigation = None
        self.record_link = None
        self.window_requests = 0
        self.active_filters = {}
        self.observed_dirty = None
        self.tracked_edits = None
        self.draft = None
        self.lookup = None
        self.world = None
        self.network_enabled = False
        self.network = set()
        self.network_epoch = 0
        self.network_completed = 0
        self.network_failed = 0
        self.client_errors = deque(maxlen=8)
        self.client_error_epoch = 0
        self.navigation_epoch = 0
        self.context_revision = 0
        self.lifecycle = asyncio.Event()

    def notify_lifecycle(self):
        notice, self.lifecycle = self.lifecycle, asyncio.Event()
        notice.set()

    @property
    def input_lock(self):
        return self.browser.input_lock

    async def command(self, method, params=None):
        if self.browser.tabs.get(self.target_id) is not self:
            raise OperationError("stale_tab", "The tab reference is not current: the tab was closed or the backend restarted. Call list_sites for the current tab_id.")
        if not self.session:
            response = await self.browser.cdp.call("Target.attachToTarget", {
                "targetId": self.target_id, "flatten": True,
            })
            self.session = response["sessionId"]
            await self.browser.cdp.call("Page.enable", session=self.session)
            # The managed window rarely holds OS focus while an agent works. Without focus, Modern UI defers the
            # focus and blur handlers that commit editors and toolbar clicks. Emulate a focused page for this session.
            try:
                await self.browser.cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True},
                                            session=self.session)
            except OperationError:
                self.focus_emulated = False
            else:
                self.focus_emulated = True
        input_method = method.startswith("Input.") or method == "Page.bringToFront"
        async with self.input_lock if input_method else nullcontext():
            started = asyncio.get_running_loop().time()
            try:
                return await self.browser.cdp.call(method, params, session=self.session)
            except OperationError as error:
                enriched = self.browser.prompt_timeout(error)
                if enriched is error:
                    raise
                raise enriched from error
            finally:
                elapsed = asyncio.get_running_loop().time() - started
                if elapsed >= SLOW_CDP_SECONDS:
                    # Method and duration only: parameters can carry page data or input.
                    LOG.info("slow CDP call method=%s elapsed_ms=%.0f", method, elapsed * 1000)

    async def click(self, point, *, count=1):
        coordinates = {axis: point[axis] for axis in ("x", "y")}
        async with self.input_lock:
            for click_count in range(1, count + 1):
                for kind in ("mousePressed", "mouseReleased"):
                    await self.command("Input.dispatchMouseEvent", {
                        "type": kind, "button": "left", "clickCount": click_count, **coordinates,
                    })

    async def key(self, key, *, modifiers=0):
        code = f"Key{key.upper()}" if len(key) == 1 else key
        virtual = ord(key.upper()) if len(key) == 1 else KEY_CODES[key]
        async with self.input_lock:
            for kind in ("rawKeyDown", "keyUp"):
                event = {"type": kind, "key": key, "code": code, "modifiers": modifiers,
                         "windowsVirtualKeyCode": virtual}
                if kind == "rawKeyDown" and key == "a" and modifiers == 2:
                    event["commands"] = ["selectAll"]
                await self.command("Input.dispatchKeyEvent", event)

    async def replace_text(self, value):
        if value:
            await self.command("Input.insertText", {"text": value})
        else:
            await self.key("Backspace")

    async def type_masked_date(self, value):
        if not value:
            await self.key("Backspace")
            return
        punctuation = {"/": ("Slash", 191), "-": ("Minus", 189), ".": ("Period", 190),
                       ":": ("Semicolon", 186), " ": ("Space", 32), "+": ("Equal", 187)}
        for character in value:
            code, virtual = punctuation.get(character, (f"Digit{character}", ord(character)))
            event = {"key": character, "code": code, "windowsVirtualKeyCode": virtual}
            await self.command("Input.dispatchKeyEvent", {**event, "type": "keyDown", "text": character})
            await self.command("Input.dispatchKeyEvent", {**event, "type": "keyUp"})

    async def choose_native(self, point, index, verify):
        async with self.input_lock:
            await self.click(point)
            if not await verify():
                raise OperationError("choice_focus_unconfirmed", "The intended choice did not retain focus.")
            await self.key("Home")
            for _ in range(index):
                if not await verify():
                    raise OperationError("choice_focus_unconfirmed", "The intended choice lost focus.", "unknown")
                await self.key("ArrowDown")
            if not await verify():
                raise OperationError("choice_focus_unconfirmed", "The intended choice lost focus.", "unknown")
            await self.key("Enter")

    async def hover(self, point):
        await self.command("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": point["x"], "y": point["y"]})

    async def observe_network(self):
        if not self.network_enabled:
            await self.command("Network.enable")
            await self.command("Runtime.enable")
            self.network_enabled = True

    async def page_command(self, method, params):
        """Run a command that needs the page's renderer. A native dialog (beforeunload, alert) blocks the renderer
        until it closes, so stop waiting as soon as one opens instead of running into the CDP timeout."""
        if self.dialog:
            raise OperationError("page_evaluation_failed", "A native page dialog is open.")
        opened = self.dialog_sequence
        call = asyncio.ensure_future(self.command(method, params))
        try:
            while True:
                changed = asyncio.ensure_future(self.lifecycle.wait())
                try:
                    done, _ = await asyncio.wait({call, changed}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    changed.cancel()
                if call in done:
                    return call.result()
                if self.dialog and self.dialog_sequence != opened:
                    raise OperationError("page_evaluation_failed", "A native page dialog interrupted the read.")
        finally:
            if not call.done():
                call.cancel()
                await asyncio.gather(call, return_exceptions=True)

    async def evaluate(self, expression, *, origin=None):
        if self.world is None:
            frame = (await self.command("Page.getFrameTree"))["frameTree"]["frame"]
            context = await self.page_command("Page.createIsolatedWorld", {
                "frameId": frame["id"], "worldName": "Acumatica Site MCP",
            })
            self.world = frame.get("securityOrigin"), context["executionContextId"]
        world_origin, context_id = self.world
        if origin is not None and world_origin != origin:
            raise OperationError("tab_site_changed", "The tab navigated away from the verified site.")
        try:
            response = await self.page_command("Runtime.evaluate", {
                "expression": expression, "contextId": context_id,
                "awaitPromise": True, "returnByValue": True, "userGesture": False,
            })
        except OperationError:
            self.world = None
            raise
        if "exceptionDetails" in response:
            raise OperationError("page_evaluation_failed", "The page changed or Chrome could not inspect it.")
        value = response.get("result", {}).get("value")
        return value

    async def evaluate_page(self, expression):
        """Evaluate a fixed reader in the page's main world. Return None when the page cannot answer."""
        response = await self.page_command("Runtime.evaluate", {
            "expression": expression, "returnByValue": True, "awaitPromise": False,
            "userGesture": False, "silent": True,
        })
        if "exceptionDetails" in response:
            return None
        return response.get("result", {}).get("value")


class Browser:
    def __init__(self, profile, managed):
        self.id = uuid4().hex
        self.profile, self.managed = profile, managed
        self.cdp, self.endpoint = None, None
        self.state = "not_checked"
        self.unconfirmed_connection = None
        # A port file left behind by a Chrome that has exited. Chrome writes a new file when it starts again.
        self.stale_endpoint = None
        self.tabs = {}
        self.read_only_targets = set()
        self.openers = {}
        self.connect_lock = asyncio.Lock()
        self.inventory_lock = asyncio.Lock()
        self.input_lock = InputLock()
        self.target_sequence = 0
        self.target_events = {}

    def restrict_tab(self, target_id):
        pending = [target_id]
        while pending:
            target = pending.pop()
            if target not in self.read_only_targets:
                self.read_only_targets.add(target)
                pending.extend(child for child, parent in self.openers.items() if parent == target)

    def observe_opener(self, target, info):
        if opener := info.get("openerId"):
            self.openers[target] = opener
            if opener in self.read_only_targets:
                self.restrict_tab(target)

    def event(self, session, method, params):
        if method in {"Target.targetCreated", "Target.targetInfoChanged"}:
            info = params.get("targetInfo", {})
            target = info.get("targetId")
            if target and info.get("type") == "page":
                self.observe_opener(target, info)
                previous = self.target_events.get(target)
                self.target_sequence += 1
                self.target_events[target] = (previous[0] if previous else self.target_sequence, info)
                if len(self.target_events) > 256:
                    self.target_events.pop(next(iter(self.target_events)))
                opener = self.tabs.get(info.get("openerId"))
                if opener and opener.action_navigation:
                    opener.notify_lifecycle()
        elif method == "Target.detachedFromTarget":
            tab = next((tab for tab in self.tabs.values() if tab.session == params.get("sessionId")), None)
            if tab is not None:
                tab.session = None
                tab.world = None
                tab.network_enabled = False
                tab.network.clear()
                tab.record_link = None
                tab.notify_lifecycle()
        elif method == "Target.targetDestroyed":
            self.target_events.pop(params.get("targetId"), None)
            self.read_only_targets.discard(params.get("targetId"))
            self.openers.pop(params.get("targetId"), None)
            tab = self.tabs.pop(params.get("targetId"), None)
            if tab is not None:
                tab.notify_lifecycle()
        elif method in ("Page.javascriptDialogOpening", "Page.javascriptDialogClosed", "Page.frameNavigated",
                        "Page.navigatedWithinDocument", "Page.windowOpen"):
            tab = next((tab for tab in self.tabs.values() if tab.session == session), None)
            if tab is not None:
                if method == "Page.windowOpen":
                    tab.window_requests += 1
                    tab.notify_lifecycle()
                elif method == "Page.javascriptDialogOpening":
                    tab.dialog = params.get("type", "dialog")
                    tab.dialog_sequence += 1
                    tab.notify_lifecycle()
                elif method == "Page.javascriptDialogClosed":
                    tab.dialog = None
                    tab.notify_lifecycle()
                elif method == "Page.navigatedWithinDocument":
                    tab.record_link = None
                    tab.last_verified_record = None
                    tab.last_verified_screen = None
                    tab.notify_lifecycle()
                elif not params.get("frame", {}).get("parentId"):
                    tab.navigation_epoch += 1
                    tab.site = None
                    tab.active_filters.clear()
                    tab.observed_dirty = None
                    tab.tracked_edits = None
                    tab.last_verified_record = None
                    tab.last_verified_screen = None
                    tab.pending_row_delete = None
                    tab.record_link = None
                    tab.draft = None
                    tab.lookup = None
                    tab.world = None
                    tab.network.clear()
                    tab.client_errors.clear()
                    tab.notify_lifecycle()
        elif method == "Runtime.exceptionThrown":
            tab = next((tab for tab in self.tabs.values() if tab.session == session), None)
            if tab is not None:
                details = params.get("exceptionDetails", {})
                name = (details.get("exception") or {}).get("className", "")
                tab.client_error_epoch += 1
                tab.client_errors.append({
                    "sequence": tab.client_error_epoch,
                    "kind": name if isinstance(name, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,39}", name)
                    else "JavaScriptError",
                })
        elif method in ("Network.requestWillBeSent", "Network.loadingFinished", "Network.loadingFailed"):
            tab = next((tab for tab in self.tabs.values() if tab.session == session), None)
            if tab is not None:
                request_id = params.get("requestId")
                if method == "Network.requestWillBeSent":
                    request = params.get("request", {})
                    base = (tab.site or {}).get("base_url") or (tab.record_link or {}).get("base")
                    if (base and params.get("type") in ("XHR", "Fetch") and request.get("method") == "POST"
                            and request.get("url", "").startswith(base)):
                        tab.network.add(request_id)
                        tab.network_epoch += 1
                else:
                    if request_id in tab.network:
                        if method == "Network.loadingFinished":
                            tab.network_completed += 1
                        else:
                            tab.network_failed += 1
                    tab.network.discard(request_id)

    def status(self):
        state = self.state
        if state == "connected" and not self.cdp.connected:
            state = "disconnected"
        result = {"browser_id": self.id, "managed": self.managed, "state": state}
        if not self.managed:
            if state == "connecting":
                result["action"] = "Allow the debugging connection in Chrome if prompted."
            elif state in ("connect_timeout", "connection_denied", "connection_cancelled"):
                result["action"] = "When ready to allow the debugging connection in Chrome, call list_sites with retry_chrome=true."
        elif state in {"debugging_unavailable", "not_running"}:
            result["action"] = "Managed Chrome is not running. open_site with the intended URL starts it."
        elif state == "connection_failed":
            result["action"] = "Use open_site with the intended URL; it starts managed Chrome when needed."
        return result

    async def connect(self, timeout=None, *, retry_confirmation=False):
        if timeout is None:
            timeout = 15 if self.managed else 30
        async with self.connect_lock:
            try:
                endpoint = debug_endpoint(self.profile)
            except FileNotFoundError:
                self.state = "debugging_unavailable"
                return False
            except (OSError, ValueError):
                self.state = "debug_port_unreadable"
                return False
            if self.cdp is not None and self.cdp.connected and self.endpoint == endpoint:
                return True
            if endpoint == self.stale_endpoint:
                self.state = "not_running"
                return False
            if self.unconfirmed_connection and self.unconfirmed_connection[0] == endpoint and not retry_confirmation:
                self.state = self.unconfirmed_connection[1]
                return False
            self.unconfirmed_connection = None
            if self.cdp is not None:
                await self.cdp.close()
                self.tabs.clear()
                self.target_events.clear()
            if self.endpoint != endpoint:
                self.read_only_targets.clear()
                self.openers.clear()
            self.state = "connecting"
            try:
                async with asyncio.timeout(timeout):
                    socket = await WebSocket.connect(endpoint, timeout)
                    self.cdp = CDP(socket, timeout, self.event)
                    await self.cdp.call("Browser.getVersion")
                    await self.cdp.call("Target.setDiscoverTargets", {"discover": True})
            except TimeoutError:
                self.state = "connect_timeout"
            except OperationError as error:
                self.state = {"debug_connection_denied": "connection_denied",
                              "chrome_timeout": "connect_timeout"}.get(error.details["code"], "connection_failed")
            except ConnectionRefusedError:
                # Nothing listens on the recorded port: this Chrome is no longer running.
                self.state = "not_running"
                if self.managed:
                    # The managed profile always starts Chrome on a new port, so this endpoint stays dead.
                    self.stale_endpoint = endpoint
            except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                self.state = "connection_failed"
            except asyncio.CancelledError:
                self.state = "connection_cancelled"
                if not self.managed:
                    self.unconfirmed_connection = (endpoint, self.state)
                if self.cdp is not None:
                    await self.cdp.close()
                raise
            else:
                self.cdp.timeout = 7
                self.state, self.endpoint = "connected", endpoint
                return True
            if not self.managed and self.state in ("connect_timeout", "connection_denied"):
                self.unconfirmed_connection = (endpoint, self.state)
            if self.cdp is not None:
                await self.cdp.close()
            return False

    def tab(self, target_id):
        if target_id not in self.tabs:
            self.tabs[target_id] = Tab(self, target_id)
        return self.tabs[target_id]

    async def targets(self):
        async with self.inventory_lock:
            response = await self.cdp.call("Target.getTargets")
            targets = {info["targetId"]: info for info in response["targetInfos"]
                       if info["type"] == "page"}
            for key, info in targets.items():
                self.observe_opener(key, info)
            self.tabs = {key: tab for key, tab in self.tabs.items() if key in targets}
            inventory = []
            for key, info in targets.items():
                tab = self.tab(key)
                tab.opener_id = info.get("openerId")
                inventory.append((tab, info.get("url", "")))
            return inventory

    def children_after(self, tab, sequence):
        return [info for first, info in self.target_events.values()
                if first > sequence and info.get("openerId") == tab.target_id]

    def prompt_timeout(self, error):
        if error.details["code"] == "chrome_timeout":
            tabs = [tab for tab in self.tabs.values() if tab.dialog]
            if len(tabs) == 1:
                return OperationError("chrome_timeout", "Chrome timed out while a native dialog was open. Check its owning tab.",
                                      error.details["outcome"], blocking_tab_id=tabs[0].id,
                                      dialog_kind="native", dialog=tabs[0].dialog)
        return error

    async def open_tab(self, url):
        async with self.inventory_lock:
            try:
                created = await self.cdp.call("Target.createTarget", {"url": url})
            except OperationError as error:
                enriched = self.prompt_timeout(error)
                if enriched is error:
                    raise
                raise enriched from error
            return self.tab(created["targetId"])


class Browsers:
    def __init__(self, config):
        self.config = config
        settings = config.data
        paths = settings.get("chrome_data_dirs", [])
        if not isinstance(paths, list) or not all(isinstance(item, str) and item for item in paths):
            raise ValueError("chrome_data_dirs must be a list of profile directories.")
        discover_standard = settings.get("discover_standard_chrome", False)
        if type(discover_standard) is not bool:
            raise ValueError("discover_standard_chrome must be a boolean.")
        if not isinstance(settings.get("chrome_executable", ""), str):
            raise ValueError("chrome_executable must be a path.")
        if not isinstance(settings.get("managed_profile", ""), str):
            raise ValueError("managed_profile must be a path.")
        self.allow_save_prompts = settings.get("allow_chrome_save_prompts", False)
        if type(self.allow_save_prompts) is not bool:
            raise ValueError("allow_chrome_save_prompts must be a boolean.")
        managed = config.local_path(settings["managed_profile"]) if settings.get("managed_profile") else MANAGED_DIR
        if managed.resolve() == APP_DIR.resolve():
            raise ValueError("managed_profile must be separate from the standard Chrome data directory.")
        profiles = [*(config.local_path(path) for path in paths), managed]
        if discover_standard:
            profiles.insert(0, APP_DIR)
        self.browsers = [Browser(path, path == managed.resolve())
                         for path in dict.fromkeys(path.resolve() for path in profiles)]
        self.managed = next(browser for browser in self.browsers if browser.managed)
        self.launch_lock = asyncio.Lock()
        self.process = None

    def status(self):
        return [browser.status() for browser in self.browsers]

    async def connected(self, *, retry_confirmation=False):
        states = await asyncio.gather(
            *(browser.connect(retry_confirmation=retry_confirmation) for browser in self.browsers))
        return [browser for browser, active in zip(self.browsers, states) if active]

    async def for_open(self):
        async with self.launch_lock:
            if await self.managed.connect():
                return self.managed
            for browser in self.browsers:
                if not browser.managed and browser.state == "connected" and browser.cdp.connected:
                    return browser
            profile = self.managed.profile
            try:
                profile.mkdir(parents=True, exist_ok=True)
                if self.process is None or self.process.poll() is not None:
                    executable = chrome_executable(self.config)
                    if not self.allow_save_prompts and self.managed.state not in ("connection_denied", "connect_timeout"):
                        try:
                            disable_save_prompts(profile)
                        except (OSError, ValueError, AttributeError):
                            LOG.warning("Could not configure save prompts for the managed Chrome profile.")
                    self.process = subprocess.Popen(
                        [str(executable), f"--user-data-dir={profile}",
                         "--remote-debugging-port=0", "--no-first-run", "about:blank"],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
            except OSError as error:
                raise OperationError("chrome_launch_failed", "Check the Chrome executable and managed profile.") from error
            deadline = asyncio.get_running_loop().time() + 12
            while asyncio.get_running_loop().time() < deadline:
                if await self.managed.connect(timeout=1):
                    return self.managed
                await asyncio.sleep(0.25)
        raise OperationError("chrome_launch_timeout", "Chrome did not expose CDP for the managed profile.", "unknown")

    def get_tab(self, tab_id):
        for browser in self.browsers:
            if browser.cdp is not None and browser.cdp.connected:
                for tab in browser.tabs.values():
                    if tab.id == tab_id:
                        return tab
        raise OperationError("stale_tab", "The tab reference is not current: the tab was closed or the backend restarted. Call list_sites for the current tab_id.")

    async def close(self):
        await asyncio.gather(*(browser.cdp.close() for browser in self.browsers if browser.cdp is not None))

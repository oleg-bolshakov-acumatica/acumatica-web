import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from acumatica_contract import OperationError
from acumatica_proxy.browser import APP_DIR, Browser, Browsers, disable_save_prompts


ROOT = Path(__file__).resolve().parents[1]


def browsers(**settings):
    return Browsers(SimpleNamespace(data={"managed_profile": ".local/test-managed", **settings},
                                    local_path=lambda value: ROOT / value))


class BrowserProfileTests(unittest.IsolatedAsyncioTestCase):
    def test_standard_profile_discovery_is_opt_in(self):
        default = browsers()
        self.assertEqual(default.browsers, [default.managed])
        opted_in = browsers(discover_standard_chrome=True)
        self.assertIn(APP_DIR.resolve(), [browser.profile for browser in opted_in.browsers])

    async def test_open_site_reuses_managed_profile_without_probing_standard_chrome(self):
        manager = browsers(discover_standard_chrome=True)
        standard = next(browser for browser in manager.browsers if not browser.managed)
        with (patch.object(standard, "connect", new_callable=AsyncMock) as connect_standard,
              patch.object(manager.managed, "connect", new_callable=AsyncMock, return_value=True),
              patch("acumatica_proxy.browser.disable_save_prompts") as preferences,
              patch("acumatica_proxy.browser.subprocess.Popen") as launch):
            self.assertIs(await manager.for_open(), manager.managed)
            self.assertIs(await manager.for_open(), manager.managed)
        connect_standard.assert_not_awaited()
        launch.assert_not_called()
        preferences.assert_not_called()

    async def test_cold_open_launches_one_dedicated_profile_for_concurrent_clients(self):
        manager = browsers(discover_standard_chrome=True)
        standard = next(browser for browser in manager.browsers if not browser.managed)
        standard.state = "connecting"
        standard.cdp = SimpleNamespace(connected=True)
        chrome = ROOT / ".local" / "chrome.exe"
        with (patch.object(standard, "connect", new_callable=AsyncMock) as connect_standard,
              patch.object(manager.managed, "connect", new_callable=AsyncMock, side_effect=[False, True, True]),
              patch.object(Path, "mkdir"),
              patch("acumatica_proxy.browser.disable_save_prompts") as preferences,
              patch("acumatica_proxy.browser.chrome_executable", return_value=chrome),
              patch("acumatica_proxy.browser.subprocess.Popen") as launch):
            selected = await asyncio.gather(manager.for_open(), manager.for_open())
        self.assertEqual(selected, [manager.managed, manager.managed])
        connect_standard.assert_not_awaited()
        launch.assert_called_once()
        preferences.assert_called_once_with(manager.managed.profile)
        command = launch.call_args.args[0]
        self.assertIn(f"--user-data-dir={manager.managed.profile}", command)
        self.assertIn("--remote-debugging-port=0", command)

    def test_save_prompts_default_off_in_fresh_and_existing_managed_profiles(self):
        with TemporaryDirectory(dir=ROOT) as temporary:
            root = Path(temporary).resolve()
            disable_save_prompts(root)
            default = root / "Default" / "Preferences"
            expected = {"credentials_enable_service": False,
                        "autofill": {"profile_enabled": False, "credit_card_enabled": False}}
            self.assertEqual(json.loads(default.read_text(encoding="utf-8")), expected)

            (root / "Local State").write_text('{"profile":{"last_used":"Profile 2"}}', encoding="utf-8")
            other = root / "Profile 2" / "Preferences"
            other.parent.mkdir()
            other.write_text('{"autofill":{"unrelated":7},"session":{"restore_on_startup":1}}', encoding="utf-8")
            disable_save_prompts(root)
            self.assertEqual(json.loads(other.read_text(encoding="utf-8")),
                             {**expected, "autofill": {**expected["autofill"], "unrelated": 7},
                              "session": {"restore_on_startup": 1}})
            self.assertEqual(json.loads(default.read_text(encoding="utf-8")), expected)

    async def test_open_site_can_reuse_an_already_approved_browser(self):
        manager = browsers(discover_standard_chrome=True)
        standard = next(browser for browser in manager.browsers if not browser.managed)
        standard.state = "connected"
        standard.cdp = SimpleNamespace(connected=True)
        with (patch.object(standard, "connect", new_callable=AsyncMock) as connect_standard,
              patch.object(manager.managed, "connect", new_callable=AsyncMock, return_value=False),
              patch("acumatica_proxy.browser.subprocess.Popen") as launch):
            self.assertIs(await manager.for_open(), standard)
        connect_standard.assert_not_awaited()
        launch.assert_not_called()

    async def test_unconfirmed_external_connection_waits_for_explicit_retry(self):
        endpoint = "ws://127.0.0.1:8767/devtools/browser/demo"
        for error, state in ((TimeoutError(), "connect_timeout"),
                             (OperationError("debug_connection_denied", "Denied"), "connection_denied")):
            with self.subTest(state=state):
                browser = Browser(APP_DIR, managed=False)
                with (patch("acumatica_proxy.browser.debug_endpoint", return_value=endpoint),
                      patch("acumatica_proxy.browser.WebSocket.connect", new_callable=AsyncMock,
                            side_effect=error) as connect):
                    self.assertEqual(await asyncio.gather(browser.connect(), browser.connect()), [False, False])
                    self.assertEqual(browser.status()["state"], state)
                    self.assertIn("retry_chrome=true", browser.status()["action"])
                    connect.assert_awaited_once()
                    self.assertFalse(await browser.connect(retry_confirmation=True))
                    self.assertEqual(connect.await_count, 2)


class StaleManagedPortTests(unittest.IsolatedAsyncioTestCase):
    async def test_refused_managed_port_reports_not_running_until_chrome_writes_a_new_port(self):
        browser = Browser(Path(".local/test-managed"), managed=True)
        stale, fresh = "ws://127.0.0.1:50001/devtools/browser/old", "ws://127.0.0.1:50002/devtools/browser/new"
        with (patch("acumatica_proxy.browser.debug_endpoint", return_value=stale),
              patch("acumatica_proxy.browser.WebSocket.connect", new_callable=AsyncMock,
                    side_effect=ConnectionRefusedError()) as connect):
            self.assertFalse(await browser.connect())
            self.assertFalse(await browser.connect())
            self.assertEqual(browser.status()["state"], "not_running")
            self.assertIn("open_site", browser.status()["action"])
            connect.assert_awaited_once()
        with (patch("acumatica_proxy.browser.debug_endpoint", return_value=fresh),
              patch("acumatica_proxy.browser.WebSocket.connect", new_callable=AsyncMock,
                    side_effect=ConnectionRefusedError()) as connect):
            self.assertFalse(await browser.connect())
            connect.assert_awaited_once()


class PageDialogTests(unittest.IsolatedAsyncioTestCase):
    async def test_page_read_stops_waiting_when_a_native_dialog_opens(self):
        browser = Browser(Path(".local/test-managed"), managed=True)
        tab = browser.tab("page")
        tab.session = "session"
        never = asyncio.get_running_loop().create_future()

        async def blocked_call(*args, **kwargs):
            return await never

        browser.cdp = SimpleNamespace(call=blocked_call, connected=True)

        async def open_prompt():
            await asyncio.sleep(0.05)
            tab.dialog = "beforeunload"
            tab.dialog_sequence += 1
            tab.notify_lifecycle()

        prompt = asyncio.create_task(open_prompt())
        started = asyncio.get_running_loop().time()
        with self.assertRaises(OperationError) as error:
            await tab.evaluate_page("1")
        await prompt
        self.assertEqual(error.exception.details["code"], "page_evaluation_failed")
        self.assertLess(asyncio.get_running_loop().time() - started, 1)
        with self.assertRaises(OperationError):
            await tab.evaluate_page("1")

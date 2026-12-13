import asyncio
from types import SimpleNamespace
import unittest

from acumatica_proxy.diagnostics import Diagnostics


BASE = "http://example.test/Demo/"


def status(message="Executing", elapsed="00:00:01", state="in_progress", screen="PM301000"):
    return {"state": "observed", "screen_id": screen, "observations": [
        {"source": "longrun", "status": state, "message": message, "elapsed": elapsed},
    ]}


class FixtureTab:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.lifecycle = asyncio.Event()
        self.navigation_epoch = 1
        self.dialog = None
        self.replies = []
        self.watch_started = asyncio.Event()

    async def evaluate(self, expression, *, origin):
        assert origin == "http://example.test"
        assert self.replies
        reply = self.replies.pop(0)
        if callable(reply):
            self.watch_started.set()
            return await reply()
        return reply


class OperationStatusTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tab = FixtureTab()

        async def current_base(tab):
            self.assertIs(tab, self.tab)
            return BASE

        self.diagnostics = Diagnostics(SimpleNamespace(tab=lambda _: self.tab, current_base=current_base))

    async def observe(self, **args):
        return await self.diagnostics.get_operation_status("fixture", **args)

    async def test_observer_ignores_clock_only_and_returns_latest_elapsed(self):
        first, later = status(), status(elapsed="00:00:02")
        self.tab.replies = [first, first, {"snapshot": later, "wake": "deadline"}]
        initial = await self.observe()
        result = await self.observe(after=initial["observation_id"], wait_ms=250)
        self.assertFalse(result["observation_changed"])
        self.assertEqual(result["observations"][0]["elapsed"], "00:00:02")
        self.assertNotIn("wake", result)

    async def test_changed_observation_is_redacted_before_returning(self):
        first = status()
        finished = status("Trace password=fixture-secret", state="completed_with_warning")
        self.tab.replies = [first, first, {"snapshot": finished, "wake": "mutation"}]
        initial = await self.observe()
        result = await self.observe(after=initial["observation_id"], wait_ms=300)
        self.assertTrue(result["observation_changed"])
        self.assertEqual(result["observations"][0]["message"], "Trace password=[redacted]")

    async def test_poll_fallback_when_observer_is_unavailable(self):
        first = status()
        finished = status("Completed", state="completed")
        self.tab.replies = [first, first, {"snapshot": first, "wake": "unavailable"}, finished]
        initial = await self.observe()
        result = await self.observe(after=initial["observation_id"], wait_ms=300)
        self.assertTrue(result["observation_changed"])
        self.assertEqual(result["observations"][0]["status"], "completed")

    async def test_navigation_interrupts_watch_and_wait_releases_tab_lock(self):
        first = status()

        async def waiting():
            await asyncio.Future()

        self.tab.replies = [first, first, waiting]
        initial = await self.observe()
        waiter = asyncio.create_task(self.observe(after=initial["observation_id"], wait_ms=2000))
        await asyncio.wait_for(self.tab.watch_started.wait(), 1)
        async with asyncio.timeout(1), self.tab.lock:
            self.tab.navigation_epoch += 1
            self.tab.lifecycle.set()
        result = await asyncio.wait_for(waiter, 1)
        self.assertEqual(result["state"], "screen_changed")
        self.assertEqual(result["observations"], [])

    async def test_observation_from_different_screen_is_not_reported_as_completion(self):
        first = status()
        wrong_screen = status("Completed", state="completed", screen="AR301000")
        self.tab.replies = [first, first, {"snapshot": wrong_screen, "wake": "frame"}]
        initial = await self.observe()
        result = await self.observe(after=initial["observation_id"], wait_ms=300)
        self.assertEqual(result["state"], "screen_changed")
        self.assertEqual(result["observations"], [])

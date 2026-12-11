"""Run with: python -m unittest discover -s tests -p 'test_runtime*.py'."""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from runtime_support import FakeConfigEntries, load_runtime

PREVIEW = {"max_brightness": 40, "min_kelvin": 2000, "max_kelvin": 3000, "shaping_function": "triangular"}


class LivePreviewSettingsTests(unittest.IsolatedAsyncioTestCase):
    """While a preview is on, everything that reads the settings follows it."""

    def setUp(self):
        self.runtime = load_runtime()
        self.data = {
            "lights": ["light.desk"],
            "transition": 5,
            "max_brightness": 90,
            "light_settings": {},
            "pl_live_preview_settings": dict(PREVIEW),
        }
        self.light = SimpleNamespace(state="on", name="Desk", attributes={})
        self.hass = SimpleNamespace(
            config_entries=FakeConfigEntries({"entry": self.data}),
            states=SimpleNamespace(get=lambda eid: self.light),
            services=SimpleNamespace(async_call=AsyncMock()),
        )
        self.runtime.control._compute_phase_with_optional_override = lambda *a: 0.5
        self.runtime.package.sensor._compute_phase_with_optional_override = lambda *a: (0.5, None)

    def test_effective_settings_overlay_the_preview_and_its_boost(self):
        boost = self.runtime.package.boost
        settings = boost.effective_settings(self.data)
        self.assertEqual(settings["max_brightness"], 40)
        self.assertEqual(settings["shaping_function"], "triangular")
        self.data["pl_live_preview_settings"].update(boost_active=True, boost_shaping_function="eased_triangular")
        self.assertEqual(boost.effective_settings(self.data)["shaping_function"], "eased_triangular")
        # The preview's boost replaces the setup's: off in the preview means off.
        self.data.update(boost_active=True, boost_shaping_function="time_warped_sine")
        self.data["pl_live_preview_settings"]["boost_active"] = False
        self.assertEqual(boost.effective_settings(self.data)["shaping_function"], "triangular")

    async def test_commands_follow_the_preview_with_a_short_transition(self):
        await self.runtime.control.async_update_lights_for_entry(self.hass, "entry", force=True)
        payload = self.hass.services.async_call.call_args.args[2]
        self.assertEqual(payload["brightness_pct"], 40)
        self.assertEqual(payload["color_temp_kelvin"], 3000)
        self.assertEqual(payload["transition"], 1.0)

        del self.data["pl_live_preview_settings"]
        await self.runtime.control.async_update_lights_for_entry(self.hass, "entry", force=True)
        payload = self.hass.services.async_call.call_args.args[2]
        self.assertEqual(payload["brightness_pct"], 90)
        self.assertEqual(payload["transition"], 5)

    async def test_diagnostics_match_the_previewed_commands(self):
        sensor = self.runtime.package.sensor
        adaptation = sensor.PeriodicLightsAdaptationSensor(self.hass, "entry", "Room", "light.desk")
        desired = sensor.PeriodicLightsBrightnessSensor(self.hass, "entry", "Room")
        desired._recalculate()
        await self.runtime.control.async_update_lights_for_entry(self.hass, "entry", force=True)
        payload = self.hass.services.async_call.call_args.args[2]
        attrs = adaptation.extra_state_attributes
        self.assertEqual(attrs["target_brightness_pct"], payload["brightness_pct"])
        self.assertEqual(attrs["target_color_temp_kelvin"], payload["color_temp_kelvin"])
        self.assertEqual(desired.native_value, 40)
        self.assertEqual(desired.extra_state_attributes["max_brightness"], 40)


class LivePreviewSessionTests(unittest.IsolatedAsyncioTestCase):
    """Starting, changing, and ending a preview, and how its commands are spaced."""

    def setUp(self):
        self.runtime = load_runtime()
        self.lp = self.runtime.package.live_preview
        self.data = {"lights": ["light.desk"], "transition": 5}
        self.now = datetime(2026, 9, 6, 12, tzinfo=timezone.utc)
        self.runtime.modules["homeassistant.util.dt"].utcnow = lambda: self.now
        self.timers = []

        def call_later(hass, delay, fn):
            timer = SimpleNamespace(delay=delay, fn=fn, cancelled=False)
            self.timers.append(timer)
            return lambda: setattr(timer, "cancelled", True)

        self.lp.async_call_later = call_later
        self.sent = []

        async def update(hass, entry_id, *, force=False):
            self.sent.append(dict(self.data.get("pl_live_preview_settings") or {}))

        self.lp.async_update_lights_for_entry = update
        self.tasks = []
        self.hass = SimpleNamespace(
            config_entries=FakeConfigEntries({"entry": self.data}),
            async_create_task=lambda coro: self.tasks.append(asyncio.ensure_future(coro)),
        )
        self.owner = object()
        self.on_end = Mock()

    async def settle(self):
        await asyncio.gather(*self.tasks)
        self.tasks.clear()

    def pending(self):
        return [t for t in self.timers if not t.cancelled]

    async def fire(self, timer):
        self.timers.remove(timer)
        timer.fn(None)
        await self.settle()

    async def test_first_settings_are_sent_at_once_and_later_ones_once_lights_settle(self):
        self.assertTrue(self.lp.async_start_live_preview(self.hass, "entry", {"max_brightness": 10}, self.owner, self.on_end))
        await self.settle()
        self.assertEqual(self.sent, [{"max_brightness": 10}])

        self.now += timedelta(seconds=0.5)
        self.lp.async_update_live_preview(self.hass, "entry", {"max_brightness": 20}, self.owner)
        self.lp.async_update_live_preview(self.hass, "entry", {"max_brightness": 30}, self.owner)
        [timer] = self.pending()
        # The 5 s transition is capped at 1 s, plus 1 s to settle, less the 0.5 s passed.
        self.assertAlmostEqual(timer.delay, 1.5)
        await self.fire(timer)
        self.assertEqual(self.sent[-1], {"max_brightness": 30})
        self.assertEqual(len(self.sent), 2)

        self.now += timedelta(seconds=5)
        self.lp.async_update_live_preview(self.hass, "entry", {"max_brightness": 50}, self.owner)
        await self.settle()
        self.assertEqual(self.sent[-1], {"max_brightness": 50})
        self.assertEqual(self.pending(), [])

    async def test_only_the_owner_can_change_or_stop_it(self):
        self.lp.async_start_live_preview(self.hass, "entry", {"max_brightness": 10}, self.owner, self.on_end)
        await self.settle()
        self.assertFalse(self.lp.async_update_live_preview(self.hass, "entry", {"max_brightness": 20}, object()))
        self.lp.async_stop_live_preview(self.hass, "entry", object())
        self.assertEqual(self.data["pl_live_preview_settings"], {"max_brightness": 10})

    async def test_stopping_restores_the_setup_once_the_last_command_settles(self):
        self.lp.async_start_live_preview(self.hass, "entry", {"max_brightness": 10}, self.owner, self.on_end)
        await self.settle()
        self.now += timedelta(seconds=0.5)
        self.lp.async_update_live_preview(self.hass, "entry", {"max_brightness": 20}, self.owner)
        self.lp.async_stop_live_preview(self.hass, "entry", self.owner)
        self.assertNotIn("pl_live_preview_settings", self.data)
        self.assertNotIn("pl_live_preview", self.data)
        restore = self.pending()
        # The pending preview command was cancelled; only the restore remains.
        self.assertEqual(len(restore), 1)
        self.assertAlmostEqual(restore[0].delay, 1.5)
        await self.fire(restore[0])
        self.assertEqual(self.sent[-1], {})
        self.on_end.assert_not_called()

    async def test_a_new_preview_replaces_the_old_and_tells_its_owner(self):
        self.lp.async_start_live_preview(self.hass, "entry", {"max_brightness": 10}, self.owner, self.on_end)
        await self.settle()
        other_end = Mock()
        self.lp.async_start_live_preview(self.hass, "entry", {"max_brightness": 60}, object(), other_end)
        self.on_end.assert_called_once_with("replaced")
        other_end.assert_not_called()
        self.assertEqual(self.data["pl_live_preview_settings"], {"max_brightness": 60})
        # It waits for the replaced preview's command to settle.
        self.assertEqual(len(self.pending()), 1)

    async def test_unloading_ends_the_preview_without_commands(self):
        self.lp.async_start_live_preview(self.hass, "entry", {"max_brightness": 10}, self.owner, self.on_end)
        await self.settle()
        self.lp.async_update_live_preview(self.hass, "entry", {"max_brightness": 20}, self.owner)
        self.lp.end_live_preview_on_unload(self.data)
        self.on_end.assert_called_once_with("unloaded")
        self.assertEqual(self.pending(), [])
        self.assertNotIn("pl_live_preview_settings", self.data)

    async def test_a_pending_restore_is_cancelled_by_unload_or_a_new_preview(self):
        for finish in ("unload", "restart"):
            with self.subTest(finish=finish):
                self.lp.async_start_live_preview(self.hass, "entry", {"max_brightness": 10}, self.owner, self.on_end)
                await self.settle()
                self.now += timedelta(seconds=0.5)
                self.lp.async_stop_live_preview(self.hass, "entry", self.owner)
                [restore] = self.pending()
                if finish == "unload":
                    self.lp.end_live_preview_on_unload(self.data)
                else:
                    self.lp.async_start_live_preview(self.hass, "entry", {"max_brightness": 70}, self.owner, self.on_end)
                    await self.settle()
                self.assertTrue(restore.cancelled)
                self.assertNotIn("pl_live_preview_restore", self.data)
                self.lp.end_live_preview_on_unload(self.data)
                self.timers.clear()

    async def test_a_reloaded_setup_is_not_restored_by_the_old_session(self):
        self.lp.async_start_live_preview(self.hass, "entry", {"max_brightness": 10}, self.owner, self.on_end)
        await self.settle()
        self.now += timedelta(seconds=0.5)
        self.lp.async_stop_live_preview(self.hass, "entry", self.owner)
        [restore] = self.pending()
        self.hass.config_entries.set_runtime("entry", {"lights": ["light.desk"]})
        await self.fire(restore)
        self.assertEqual(len(self.sent), 1)


if __name__ == "__main__":
    unittest.main()

"""Run with: python -m unittest discover -s tests -p 'test_runtime*.py'."""
import unittest
from datetime import datetime, timedelta
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from runtime_support import FakeConfigEntries, load_runtime

ZONE = ZoneInfo("America/Los_Angeles")
DAY = datetime(2026, 9, 6, tzinfo=ZONE)


class SimulationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.runtime = load_runtime()
        self.sim = self.runtime.package.simulation
        self.dt = self.runtime.modules["homeassistant.util.dt"]
        self.cycle = self.runtime.package.solar_curve.SolarCycle(
            sunrise=DAY.replace(hour=6, minute=40),
            sunset=DAY.replace(hour=19, minute=20),
            midday=DAY.replace(hour=13),
            night_midpoint=DAY.replace(hour=1),
        )
        self.runtime.control.daily_pct = lambda hass: (0, self.cycle)
        self.light = SimpleNamespace(state="on", attributes={})

    def settings(self, **extra):
        return {
            "lights": ["light.desk", "light.lamp"],
            "min_brightness": 10,
            "max_brightness": 90,
            "min_kelvin": 2200,
            "max_kelvin": 5500,
            "shaping_function": "time_warped_sine",
            "shaping_param": 1.4,
            "separate_temperature_curve": True,
            "temperature_shaping_function": "eased_triangular",
            "temperature_shaping_param": 2.0,
            "temperature_use_fixed_min_time": True,
            "temperature_fixed_min_time": "03:30:00",
            "light_settings": {"light.lamp": {"min_brightness": 40, "max_kelvin": 4000}},
            **extra,
        }

    async def sent_at(self, data, at):
        """Run a real forced update at a time and return each light's command data."""
        self.dt.utcnow = lambda: at
        hass = SimpleNamespace(
            config_entries=FakeConfigEntries({"entry": data}),
            states=SimpleNamespace(get=lambda eid: self.light),
            services=SimpleNamespace(async_call=AsyncMock()),
        )
        await self.runtime.control.async_update_lights_for_entry(hass, "entry", force=True)
        sent = {}
        for call in hass.services.async_call.await_args_list:
            _, service, svc_data = call.args[:3]
            for light_id in svc_data["entity_id"]:
                sent[light_id] = (service, svc_data)
        return sent

    async def test_targets_match_the_commands_live_control_sends(self):
        boost_end = DAY.replace(hour=18)
        cases = {
            "linked": self.settings(separate_temperature_curve=False),
            "separate": self.settings(),
            "boost": self.settings(boost_active=True, boost_until=boost_end.timestamp()),
            "bedtime": self.settings(bedtime=True),
            "brightness off": self.settings(brightness_enabled=False),
        }
        for name, data in cases.items():
            for hour in (2, 7, 13, 17, 21):
                at = DAY.replace(hour=hour, minute=25)
                sent = await self.sent_at(data, at)
                for light_id in ("light.desk", "light.lamp"):
                    with self.subTest(case=name, hour=hour, light=light_id):
                        settings = self.sim.simulation_settings(data, {}, light_id)
                        point = self.sim.target_at(settings, at, self.cycle, light_id)
                        service, svc_data = sent[light_id]
                        if point["turns_off"]:
                            self.assertEqual(service, "turn_off")
                            continue
                        self.assertEqual(service, "turn_on")
                        self.assertEqual(svc_data.get("brightness_pct"), point["brightness_pct"])
                        self.assertEqual(svc_data.get("color_temp_kelvin"), point["color_temp_kelvin"])

    def test_boost_follows_its_end_time_within_the_day(self):
        end = DAY.replace(hour=12)
        settings = self.sim.simulation_settings(
            None, {"boost_active": True, "boost_until": end.timestamp(), "boost_shaping_param": 0.3}
        )
        before = self.sim.target_at(settings, end - timedelta(minutes=5), self.cycle)
        after = self.sim.target_at(settings, end + timedelta(minutes=5), self.cycle)
        self.assertTrue(before["boost"])
        self.assertFalse(after["boost"])
        plain = self.sim.target_at(
            self.sim.simulation_settings(None, {}), end - timedelta(minutes=5), self.cycle
        )
        self.assertGreater(before["shaped"], plain["shaped"])

    def test_days_are_sampled_in_real_time_across_daylight_saving(self):
        for month, day, hours in [(3, 8, 23), (11, 1, 25), (9, 6, 24)]:
            with self.subTest(month=month):
                start = datetime(2026, month, day, tzinfo=ZONE)
                end = (start + timedelta(days=1, hours=2)).replace(hour=0)
                points = self.sim.simulate_day({}, start, end, self.cycle, timedelta(minutes=5))
                self.assertEqual(len(points), hours * 12 + 1)
                times = [datetime.fromisoformat(p["time"]) for p in points]
                self.assertTrue(all((b - a).total_seconds() == 300 for a, b in pairwise(times)))

    def test_settings_snapshot_layers_defaults_entry_and_overrides(self):
        data = self.settings(separate_temperature_curve=True)
        del data["temperature_shaping_param"]
        before = repr(data)
        settings = self.sim.simulation_settings(data, {"max_brightness": 70}, "light.lamp")
        self.assertEqual(repr(data), before)
        self.assertEqual(settings["max_brightness"], 70)
        self.assertEqual(settings["min_kelvin"], 2200)
        self.assertEqual(settings["light_settings"], {"light.lamp": data["light_settings"]["light.lamp"]})
        self.assertNotIn("lights", settings)
        # An unset separate value falls back to the shared one, as live control does.
        self.assertNotIn("temperature_shaping_param", settings)
        public = self.sim.public_settings(settings)
        self.assertEqual(public["temperature_shaping_param"], 1.4)
        self.assertEqual(public["temperature_fixed_min_time"], "03:30:00")

    def test_public_settings_use_the_command_formats(self):
        until = datetime(2026, 9, 6, 20, tzinfo=ZoneInfo("UTC"))
        public = self.sim.public_settings(
            self.sim.simulation_settings({"fixed_min_time": 5400.0, "boost_until": until.timestamp()}, {})
        )
        self.assertEqual(public["fixed_min_time"], "01:30:00")
        self.assertEqual(datetime.fromisoformat(public["boost_until"]), until)


if __name__ == "__main__":
    unittest.main()

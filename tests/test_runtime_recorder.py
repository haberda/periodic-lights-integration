"""Attributes that churn stay on the live state but are kept out of the recorder."""
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from runtime_support import FakeConfigEntries, load_runtime

CYCLE_TIME = datetime(2026, 6, 1, 12, tzinfo=timezone.utc)


class UnrecordedAttributeTests(unittest.TestCase):
    def setUp(self):
        self.runtime = load_runtime()
        self.light = SimpleNamespace(state="on", name="Desk", attributes={})
        self.data = {"lights": ["light.desk"], "pl_controlled_lights": {"light.desk"}}
        self.hass = SimpleNamespace(
            config_entries=FakeConfigEntries({"entry": self.data}),
            states=SimpleNamespace(get=lambda eid: self.light),
        )
        sensor = self.runtime.package.sensor
        cycle = sensor.SolarCycle(CYCLE_TIME, CYCLE_TIME, CYCLE_TIME, CYCLE_TIME)
        sensor._compute_phase_with_optional_override = lambda *a: (0.5, cycle)
        self.runtime.control._compute_phase_with_optional_override = lambda *a: 0.5

    def assert_split(self, entity, unrecorded, recorded):
        """The unrecorded set is exact, and every name in it is a live attribute."""
        attrs = entity.extra_state_attributes
        self.assertEqual(type(entity)._unrecorded_attributes, frozenset(unrecorded))
        self.assertLessEqual(set(unrecorded), attrs.keys())
        self.assertLessEqual(set(recorded), attrs.keys())

    def test_desired_sensors_keep_curve_and_solar_timing_out_of_the_recorder(self):
        sensor = self.runtime.package.sensor
        churning = {"phase", "shaped_pct", "sunrise", "sunset", "midday", "night_midpoint"}
        for cls, recorded in (
            (sensor.PeriodicLightsBrightnessSensor, {"min_brightness", "max_brightness"}),
            (sensor.PeriodicLightsColorTempSensor, {"min_kelvin", "max_kelvin"}),
        ):
            with self.subTest(cls=cls.__name__):
                entity = cls(self.hass, "entry", "Room")
                entity._recalculate()
                self.assert_split(entity, churning, recorded)

    def test_adaptation_sensor_keeps_targets_and_command_time_out_of_the_recorder(self):
        entity = self.runtime.package.sensor.PeriodicLightsAdaptationSensor(
            self.hass, "entry", "Room", "light.desk"
        )
        self.assert_split(
            entity,
            {"target_brightness_pct", "target_color_temp_kelvin", "last_command_sent"},
            {"light", "brightness_control", "color_temperature_control"},
        )

    def test_enabled_switch_keeps_the_controlled_set_out_of_the_recorder(self):
        entity = self.runtime.package.switch.PeriodicLightsMasterSwitch(
            self.hass, "entry", "Room", ["light.desk"]
        )
        self.assert_split(
            entity,
            {"controlled_lights", "controlled_light_names"},
            {"lights", "light_names", "overridden_lights", "overridden_light_names"},
        )


if __name__ == "__main__":
    unittest.main()

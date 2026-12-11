"""Run with: python -m unittest discover -s tests -p 'test_runtime*.py'."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from runtime_support import FakeConfigEntries, load_runtime


class ApplySettingsTests(unittest.IsolatedAsyncioTestCase):
    """Saving panel settings goes through the entities, then sends one update."""

    def setUp(self):
        self.runtime = load_runtime()
        self.apply = self.runtime.package.settings_apply
        self.data = {"lights": ["light.desk"], "min_brightness": 20, "shaping_function": "gamma_sine"}
        self.hass = SimpleNamespace(
            config_entries=FakeConfigEntries({"entry": self.data}),
            states=SimpleNamespace(get=lambda eid: None if eid.endswith("missing") else SimpleNamespace(state="1")),
        )
        self.calls = []
        self.held = []

        async def call(platform, service, data, blocking, context):
            self.calls.append((platform, service, data))
            # An entity setter that starts a light update finds updates held.
            self.held.append(self.data.get("pl_applying_settings"))
            if service == "turn_on" and data["entity_id"].endswith("separate_temperature_curve"):
                self.data["separate_temperature_curve"] = True
                self.data["temperature_shaping_function"] = self.data["shaping_function"]

        self.hass.services = SimpleNamespace(async_call=call)
        registry = Mock()
        registry.async_get_entity_id = lambda platform, domain, uid: (
            f"{platform}.missing" if uid.endswith("max_kelvin") else f"{platform}.{uid}"
        )
        self.apply.er.async_get = lambda hass: registry
        self.update = AsyncMock()
        self.apply.async_update_lights_for_entry = self.update

    async def test_changed_settings_are_set_through_their_entities_in_order(self):
        result = await self.apply.async_apply_settings(self.hass, "entry", {
            "min_brightness": 20, "shaping_function": "triangular", "fixed_min_time": "05:00:00",
            "separate_temperature_curve": True, "temperature_shaping_function": "gamma_sine",
            "max_kelvin": 4000, "bedtime": True, "boost_active": True,
        }, None)
        self.assertEqual(result["changed"], [
            "separate_temperature_curve", "shaping_function", "fixed_min_time",
        ])
        self.assertEqual(result["skipped"], ["max_kelvin"])
        self.assertEqual(self.calls[1], ("select", "select_option", {
            "entity_id": "select.periodic_lights_entry_shaping_function", "option": "Triangular (linear)",
        }))
        self.assertEqual(self.calls[2][1:], ("set_value", {
            "entity_id": "time.periodic_lights_entry_fixed_min_time", "time": "05:00:00",
        }))
        self.assertEqual(self.held, [True, True, True])
        self.update.assert_awaited_once_with(self.hass, "entry", force=True)
        self.assertNotIn("pl_applying_settings", self.data)

    async def test_temperature_settings_wait_for_the_separate_curve(self):
        # A changed shared shape changes what unset temperature settings fall back to.
        result = await self.apply.async_apply_settings(self.hass, "entry", {
            "shaping_function": "triangular", "temperature_shaping_function": "gamma_sine",
            "temperature_shaping_param": 2.0,
        }, None)
        self.assertEqual(result["changed"], ["shaping_function"])
        self.data["separate_temperature_curve"] = True
        result = await self.apply.async_apply_settings(self.hass, "entry", {"temperature_shaping_param": 2.0}, None)
        self.assertEqual(result["changed"], ["temperature_shaping_param"])

    async def test_nothing_to_change_sends_nothing(self):
        result = await self.apply.async_apply_settings(self.hass, "entry", {"min_brightness": 20}, None)
        self.assertEqual(result, {"changed": [], "skipped": []})
        self.update.assert_not_awaited()

    async def test_a_failed_action_releases_light_updates(self):
        async def fail(*args, **kwargs):
            raise RuntimeError("boom")

        self.hass.services.async_call = fail
        with self.assertRaises(RuntimeError):
            await self.apply.async_apply_settings(self.hass, "entry", {"min_brightness": 50}, None)
        self.assertNotIn("pl_applying_settings", self.data)


class CreateSetupTests(unittest.IsolatedAsyncioTestCase):
    """A new setup goes through the config flow, and refusals end the flow."""

    def setUp(self):
        self.runtime = load_runtime()
        self.apply = self.runtime.package.settings_apply
        self.flow = SimpleNamespace(
            async_init=AsyncMock(return_value={"type": "form", "flow_id": "f1"}),
            async_configure=AsyncMock(),
            async_abort=Mock(),
        )
        self.hass = SimpleNamespace(config_entries=FakeConfigEntries({}))
        self.hass.config_entries.flow = self.flow
        self.apply.async_apply_settings = AsyncMock(return_value={"changed": ["shaping_function"], "skipped": []})

    async def test_the_form_gets_the_ranges_and_the_rest_is_applied(self):
        self.flow.async_configure.return_value = {"type": "create_entry", "result": SimpleNamespace(entry_id="new")}
        self.hass.config_entries.set_runtime("new", {"lights": ["light.desk"]})
        settings = {"max_brightness": 64.6, "shaping_function": "triangular"}
        entry_id, applied = await self.apply.async_create_setup(
            self.hass, "Desk", ["light.desk"], settings, SimpleNamespace(user_id="u1")
        )
        self.assertEqual((entry_id, applied["changed"]), ("new", ["shaping_function"]))
        self.assertEqual(self.flow.async_init.call_args.kwargs["context"], {"source": "user", "user_id": "u1"})
        form = self.flow.async_configure.call_args.args[1]
        self.assertEqual((form["name"], form["lights"], form["max_brightness"], form["min_brightness"]),
                         ("Desk", ["light.desk"], 65, 1))
        self.apply.async_apply_settings.assert_awaited_once()

    async def test_a_form_error_ends_the_flow(self):
        self.flow.async_configure.return_value = {"type": "form", "flow_id": "f1", "errors": {"base": "no_lights"}}
        with self.assertRaises(self.apply.SetupNotCreated) as raised:
            await self.apply.async_create_setup(self.hass, "Desk", ["light.fan"], {}, None)
        self.assertEqual(raised.exception.code, "no_lights")
        self.flow.async_abort.assert_called_once_with("f1")
        self.apply.async_apply_settings.assert_not_awaited()

    async def test_an_abort_is_reported(self):
        self.flow.async_configure.return_value = {"type": "abort", "reason": "already_configured"}
        with self.assertRaises(self.apply.SetupNotCreated) as raised:
            await self.apply.async_create_setup(self.hass, "Desk", ["light.desk"], {}, None)
        self.assertEqual(raised.exception.code, "already_configured")
        self.flow.async_abort.assert_not_called()


class HeldUpdateTests(unittest.IsolatedAsyncioTestCase):
    async def test_light_updates_wait_while_settings_are_applied(self):
        runtime = load_runtime()
        data = {"lights": ["light.desk"], "pl_applying_settings": True}
        hass = SimpleNamespace(
            config_entries=FakeConfigEntries({"entry": data}),
            states=SimpleNamespace(get=lambda eid: SimpleNamespace(state="on", name="Desk", attributes={})),
            services=SimpleNamespace(async_call=AsyncMock()),
        )
        runtime.control._compute_phase_with_optional_override = lambda *a: 0.5
        await runtime.control.async_update_lights_for_entry(hass, "entry", force=True)
        hass.services.async_call.assert_not_called()
        del data["pl_applying_settings"]
        await runtime.control.async_update_lights_for_entry(hass, "entry", force=True)
        hass.services.async_call.assert_called()


if __name__ == "__main__":
    unittest.main()

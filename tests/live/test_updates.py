"""Overlapping, cancelled, and restored updates, and the limits they respect."""
import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    mock_restore_cache,
    mock_restore_cache_with_extra_data,
)

from custom_components.periodic_lights.light_control import async_update_lights_for_entry

from .lights import FakeLight, add_fake_lights
from .test_manual_turn_on import LIGHT, overridden, step
from .test_override_lifetime import new_entry, setup_room, turn_on

REAL_CLOCK = SimpleNamespace(tick=lambda seconds: None)


async def call(hass, domain, service, entity_id, **data):
    await hass.services.async_call(domain, service, {"entity_id": entity_id, **data}, blocking=True)


# ---------- Overlapping and cancelled updates, on real time for the split update's wait ----------


async def split_room(hass):
    lamp = FakeLight("lamp")
    lamp._attr_is_on, lamp._attr_brightness = True, 100
    entry = await setup_room(hass, REAL_CLOCK, lamp, transition=1, min_brightness=10, min_kelvin=2500)
    entry.runtime_data["pl_stop_light_updates"]()
    entry.runtime_data["split_service_calls"] = True
    lamp.commands.clear()
    return entry, lamp


async def test_newer_update_replaces_a_waiting_split_update(hass):
    entry, lamp = await split_room(hass)
    await call(hass, "switch", "turn_off", "switch.room_use_fixed_minimum_time")
    await asyncio.sleep(0.1)
    assert len(lamp.commands) == 1  # brightness sent; the color step waits
    entry.runtime_data["split_service_calls"] = False
    await call(hass, "switch", "turn_on", "switch.room_bedtime")
    await asyncio.sleep(1.2)
    assert [c.get("color_temp_kelvin") for c in lamp.commands] == [None, 2500]


async def test_disabling_a_setup_does_not_cancel_a_waiting_script(hass):
    entry, lamp = await split_room(hass)
    script = asyncio.create_task(call(hass, "button", "press", "button.room_clear_overrides_and_update"))
    await asyncio.sleep(0.1)
    assert len(lamp.commands) == 1 and not script.done()
    await call(hass, "switch", "turn_off", "switch.room_enabled")
    await asyncio.wait_for(script, 0.5)  # raises if the script was cancelled
    await asyncio.sleep(1.1)
    assert len(lamp.commands) == 1


async def split_pair(hass):
    """Two lit lamps in split mode, with a brightness command just sent to the lamp only."""
    lamp, other = FakeLight("lamp"), FakeLight("other")
    lamp._attr_is_on = other._attr_is_on = True
    entry = await setup_room(hass, REAL_CLOCK, lamp, other, transition=1, min_brightness=10)
    entry.runtime_data["pl_stop_light_updates"]()
    entry.runtime_data["split_service_calls"] = True
    for each in (lamp, other):
        each.commands.clear()
    await call(hass, "light", "turn_off", LIGHT)
    await call(hass, "light", "turn_on", LIGHT)
    lamp.commands.clear()
    await asyncio.sleep(0.5)  # past the debounce delay
    assert [set(command) for command in lamp.commands] == [{"brightness", "transition"}]
    return entry, lamp, other


async def test_turn_on_does_not_cut_off_another_lights_split_update(hass):
    _, lamp, other = await split_pair(hass)
    await call(hass, "light", "turn_off", "light.other")
    await call(hass, "light", "turn_on", "light.other")
    await asyncio.sleep(1.1)  # the lamp's color step is due 1.3 s after it turned on
    assert [command.get("color_temp_kelvin") is not None for command in lamp.commands] == [False, True]
    await asyncio.sleep(1)


async def test_periodic_update_reaches_lights_outside_a_running_update(hass):
    entry, lamp, other = await split_pair(hass)
    assert other.commands == []
    entry.runtime_data["pl_last_applied"].clear()
    update = asyncio.create_task(async_update_lights_for_entry(hass, entry.entry_id))
    await asyncio.sleep(0.1)
    assert len(other.commands) == 1
    assert len(lamp.commands) == 1
    await update
    assert len(other.commands) == len(lamp.commands) == 2


# ---------- What a turn-on and a new range send ----------


async def lit_pair(hass, freezer, **data):
    lamps = FakeLight("lamp"), FakeLight("other")
    for lamp in lamps:
        lamp._attr_is_on, lamp._attr_brightness = True, 100
    entry = await setup_room(hass, freezer, *lamps, **data)
    entry.runtime_data["pl_stop_light_updates"]()
    for lamp in lamps:
        lamp.commands.clear()
    return entry, *lamps


async def test_turn_on_updates_only_the_lights_that_turned_on(hass, freezer):
    entry, lamp, other = await lit_pair(hass, freezer)
    await call(hass, "light", "turn_off", LIGHT)
    await turn_on(hass, freezer)
    assert len(lamp.commands) == 2  # the turn-on itself, then the adaptation
    assert other.commands == []

    # Two that turn on together still share one update.
    await call(hass, "light", "turn_off", [LIGHT, "light.other"])
    lamp.commands.clear()
    await call(hass, "light", "turn_on", [LIGHT, "light.other"])
    for _ in range(10):
        await step(hass, freezer)
    assert len(lamp.commands) == len(other.commands) == 2


@pytest.mark.parametrize(("entity", "value", "key", "sent"), [
    ("minimum_brightness", 100, "brightness", 255),
    ("maximum_brightness", 0, "brightness", None),
    ("minimum_color_temperature", 5000, "color_temp_kelvin", 5000),
    ("maximum_color_temperature", 2500, "color_temp_kelvin", 2500),
])
async def test_new_range_is_sent_right_away(hass, freezer, entity, value, key, sent):
    entry, lamp, other = await lit_pair(
        hass, freezer, min_brightness=0, max_brightness=100, min_kelvin=2500, max_kelvin=5000)
    await call(hass, "number", "set_value", f"number.room_{entity}", value=value)
    await step(hass, freezer)
    for each in (lamp, other):
        if sent is None:
            assert not each.is_on
        else:
            assert [command[key] for command in each.commands] == [sent]


async def test_interval_and_transition_changes_send_nothing(hass, freezer):
    entry, lamp, other = await lit_pair(hass, freezer)
    await call(hass, "number", "set_value", "number.room_transition", value=3)
    await call(hass, "number", "set_value", "number.room_update_interval", value=600)
    await step(hass, freezer)
    assert lamp.commands == other.commands == []


async def test_new_light_limit_is_sent_to_that_light_only(hass, freezer):
    entry, lamp, other = await lit_pair(hass, freezer, min_brightness=50, max_brightness=50)
    await enable_light_limit(hass, entry)
    entry.runtime_data["pl_stop_light_updates"]()
    lamp.commands.clear()
    other.commands.clear()
    await call(hass, "number", "set_value", MAX, value=20)
    await step(hass, freezer)
    assert len(lamp.commands) == 1
    assert other.commands == []


# ---------- Restoring ----------


@pytest.mark.parametrize("enabled", ["on", "off"])
async def test_restored_boost_waits_for_the_other_settings(hass, enabled):
    lamp = FakeLight("lamp")
    lamp._attr_is_on, lamp._attr_brightness = True, 60
    await add_fake_lights(hass, lamp)
    ends_at = (dt_util.utcnow() + timedelta(hours=1)).isoformat()
    mock_restore_cache(hass, [
        State("switch.room_enabled", enabled),
        State("switch.room_boost", "on", {"ends_at": ends_at}),
        State("number.room_minimum_brightness", "10"),
        State("number.room_maximum_brightness", "20"),
    ])
    entry = new_entry(hass, LIGHT, min_brightness=90, max_brightness=100)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(lamp.commands) == (1 if enabled == "on" else 0)
    assert all(26 <= command["brightness"] <= 51 for command in lamp.commands)


MAX = "number.room_lamp_max_brightness"


async def enable_light_limit(hass, entry):
    registry = er.async_get(hass)
    item = next(
        e for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.unique_id.endswith("perlight_max_brightness")
    )
    assert item.entity_id == MAX
    registry.async_update_entity(MAX, disabled_by=None)
    await reload(hass, entry)


async def reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_light_limit_follows_the_setup_until_it_is_set(hass, freezer):
    entry = await setup_room(hass, freezer, FakeLight("lamp"))
    await enable_light_limit(hass, entry)
    await reload(hass, entry)
    await call(hass, "number", "set_value", "number.room_maximum_brightness", value=30)
    assert float(hass.states.get(MAX).state) == 30
    assert entry.runtime_data["light_settings"] == {LIGHT: {}}

    # Set to the setup's own value, it is still the light's, and stays so.
    await call(hass, "number", "set_value", MAX, value=30)
    await reload(hass, entry)
    await call(hass, "number", "set_value", "number.room_maximum_brightness", value=80)
    assert float(hass.states.get(MAX).state) == 30
    assert entry.runtime_data["light_settings"] == {LIGHT: {"max_brightness": 30.0}}


@pytest.mark.parametrize(("saved", "own"), [("40", True), ("70", False)])
async def test_light_limit_saved_by_an_older_version(hass, freezer, saved, own):
    """Older versions did not record whether a value was set; equal to the setup's means no."""
    entry = await setup_room(hass, freezer, FakeLight("lamp"))
    await enable_light_limit(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    mock_restore_cache_with_extra_data(hass, [
        (State("number.room_maximum_brightness", "70"), None), (State(MAX, saved), None),
    ])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data["light_settings"] == {LIGHT: {"max_brightness": 40.0} if own else {}}


# ---------- The bulb's own color temperature range ----------


@pytest.mark.parametrize(("low", "high", "expected"), [(4900, 6500, 4900), (2000, 2700, 2700), (2000, 6500, None)])
async def test_color_temperature_stays_within_the_bulbs_range(
    hass, freezer, hass_ws_client, low, high, expected
):
    lamp = FakeLight("lamp")
    lamp._attr_min_color_temp_kelvin, lamp._attr_max_color_temp_kelvin = low, high
    # One value all day, so the test does not depend on the time.
    entry = await setup_room(hass, freezer, lamp, transition=5, min_kelvin=4000, max_kelvin=4000)
    await turn_on(hass, freezer)
    expected = expected or 4000
    assert lamp.commands[-1]["color_temp_kelvin"] == expected
    assert hass.states.get("sensor.room_lamp_adaptation").attributes["target_color_temp_kelvin"] == expected

    # A report of the limit after the transition window is the target, not an override.
    entry.runtime_data["pl_stop_light_updates"]()
    lamp.device_report(kelvin=(low + high) // 2)
    await step(hass, freezer, 20)
    entry.runtime_data["overridden_lights"].clear()
    lamp.device_report(kelvin=expected)
    await step(hass, freezer)
    assert overridden(entry) == []

    client = await hass_ws_client(hass)
    for light, value in ((LIGHT, expected), (None, 4000)):
        request = {"type": "periodic_lights/simulate", "entry_id": entry.entry_id, "step_minutes": 60}
        await client.send_json_auto_id({**request, **({"light_id": light} if light else {})})
        points = (await client.receive_json())["result"]["points"]
        assert {point["color_temp_kelvin"] for point in points} == {value}

"""When an override starts on color-only lights, and what it survives."""
import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.core import Context, State
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache_with_extra_data,
)

from custom_components.periodic_lights import light_control
from custom_components.periodic_lights.const import DOMAIN

from .lights import ColorLight, FakeLight, add_fake_lights
from .test_manual_turn_on import LIGHT, overridden, step

BLUE = (240, 100)


def new_entry(hass, *entity_ids, **data):
    entry = MockConfigEntry(
        domain=DOMAIN, title="Room", unique_id="Room",
        data={"name": "Room", "manual_lights": list(entity_ids), "transition": 0, **data},
    )
    entry.add_to_hass(hass)
    return entry


async def setup_room(hass, freezer, *lamps, **data):
    await add_fake_lights(hass, *lamps)
    entry = new_entry(hass, *(lamp.entity_id for lamp in lamps), **data)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await step(hass, freezer, 20)
    return entry


async def turn_on(hass, freezer, user=None, **data):
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": LIGHT, **data},
        context=Context(user_id=user.id if user else None), blocking=True,
    )
    for _ in range(10):
        await step(hass, freezer)


# ---------- Color-only lights ----------


async def test_color_chosen_on_a_color_only_light_is_kept(hass, freezer, hass_admin_user):
    entry = await setup_room(hass, freezer, lamp := ColorLight("lamp"))
    await turn_on(hass, freezer)
    await step(hass, freezer, 30)
    before = hass.states.get(LIGHT).attributes["brightness"]
    await turn_on(hass, freezer, hass_admin_user, hs_color=BLUE)

    assert hass.states.get(LIGHT).attributes["brightness"] == before
    assert overridden(entry) == [LIGHT]
    for _ in range(12):
        await step(hass, freezer, 300)
    assert lamp._attr_hs_color == BLUE


async def test_color_set_without_a_user_is_an_override(hass, freezer):
    entry = await setup_room(hass, freezer, lamp := ColorLight("lamp"))
    await turn_on(hass, freezer)
    # A periodic update just before the report would open a new expected-change window.
    entry.runtime_data["pl_stop_light_updates"]()
    await step(hass, freezer, 30)
    lamp.report_color(BLUE)
    await step(hass, freezer)
    assert overridden(entry) == [LIGHT]


async def test_a_color_only_lights_own_whites_are_not_overrides(hass, freezer):
    """A whole day of adapting, with late reports that differ a little from what was sent."""
    entry = await setup_room(hass, freezer, lamp := ColorLight("lamp"), min_kelvin=2000, max_kelvin=6500)
    await turn_on(hass, freezer)
    sent = set()
    for _ in range(96):
        await step(hass, freezer, 890)
        hue, saturation = lamp._attr_hs_color
        sent.add((round(hue), round(saturation)))
        lamp.report_color((hue + 3, max(0, saturation - 5)))
        await step(hass, freezer, 10)
        assert overridden(entry) == []
    assert len(sent) > 10


# ---------- Lights that become unavailable ----------


async def override_then_drop(hass, freezer, user, lamp):
    await turn_on(hass, freezer)
    await turn_on(hass, freezer, user, brightness_pct=10)
    lamp.commands.clear()
    lamp._attr_available = False
    lamp.async_write_ha_state()
    await step(hass, freezer, 60)
    lamp._attr_available = True


async def test_override_survives_a_dropout(hass, freezer, hass_admin_user):
    entry = await setup_room(hass, freezer, lamp := FakeLight("lamp"))
    await override_then_drop(hass, freezer, hass_admin_user, lamp)
    assert hass.states.get("sensor.room_lamp_adaptation").state == "light_unavailable"
    lamp.async_write_ha_state()
    await step(hass, freezer, 400)

    assert overridden(entry) == [LIGHT]
    assert lamp.commands == []
    assert hass.states.get("sensor.room_lamp_adaptation").state == "manually_overridden"


async def test_light_back_at_another_level_is_adapted(hass, freezer, hass_admin_user):
    """As after a power cut at a wall switch: the bulb returns at its own default."""
    entry = await setup_room(hass, freezer, lamp := FakeLight("lamp"))
    await override_then_drop(hass, freezer, hass_admin_user, lamp)
    lamp.device_report(brightness=255)
    for _ in range(10):
        await step(hass, freezer)
    assert overridden(entry) == []
    assert len(lamp.commands) == 1


async def test_light_back_but_off_clears_the_override(hass, freezer, hass_admin_user):
    entry = await setup_room(hass, freezer, lamp := FakeLight("lamp"))
    await override_then_drop(hass, freezer, hass_admin_user, lamp)
    lamp.device_report(is_on=False)
    await step(hass, freezer)
    assert overridden(entry) == []


# ---------- Reloads and restarts ----------


@pytest.mark.parametrize("changed_meanwhile", [False, True])
async def test_override_and_reload(hass, freezer, hass_admin_user, changed_meanwhile):
    entry = await setup_room(hass, freezer, lamp := FakeLight("lamp"))
    await turn_on(hass, freezer)
    await turn_on(hass, freezer, hass_admin_user, brightness_pct=10)
    assert await hass.config_entries.async_unload(entry.entry_id)
    if changed_meanwhile:
        lamp.device_report(brightness=200)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert overridden(entry) == ([] if changed_meanwhile else [LIGHT])
    lamp.commands.clear()
    await step(hass, freezer, 301)
    assert bool(lamp.commands) is changed_meanwhile


async def test_reload_after_removing_the_light(hass, freezer, hass_admin_user):
    entry = await setup_room(hass, freezer, FakeLight("lamp"), FakeLight("other"))
    await turn_on(hass, freezer)
    await turn_on(hass, freezer, hass_admin_user, brightness_pct=10)
    hass.config_entries.async_update_entry(entry, options={"manual_lights": ["light.other"]})
    await hass.async_block_till_done()
    assert overridden(entry) == []


@pytest.mark.parametrize(("brightness", "kept"), [(26, True), (200, False)])
async def test_override_and_restart(hass, freezer, brightness, kept):
    """At startup the light's own integration may load after this one."""
    values = {"brightness_pct": 10, "color_temp_kelvin": 3000, "in_color": False, "xy_color": None}
    mock_restore_cache_with_extra_data(
        hass, [(State("switch.room_enabled", "on"), {"overrides": {LIGHT: values}})]
    )
    entry = new_entry(hass, LIGHT)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert overridden(entry) == [LIGHT]

    lamp = FakeLight("lamp")
    lamp._attr_is_on, lamp._attr_brightness = True, brightness
    await add_fake_lights(hass, lamp)
    assert overridden(entry) == ([LIGHT] if kept else [])


async def test_overrides_are_not_restored_to_a_disabled_setup(hass, freezer):
    mock_restore_cache_with_extra_data(
        hass, [(State("switch.room_enabled", "off"), {"overrides": {LIGHT: None}})]
    )
    entry = await setup_room(hass, freezer, FakeLight("lamp"))
    assert overridden(entry) == []


# ---------- Lights that never answer ----------


async def test_a_light_that_never_answers_does_not_stop_updates(hass, monkeypatch):
    monkeypatch.setattr(light_control, "COMMAND_TIMEOUT", 0.05, raising=False)
    # Real time: the timeout needs a running clock.
    clock = SimpleNamespace(tick=lambda seconds: None)
    good, stuck = FakeLight("lamp"), FakeLight("stuck", report="slow")
    good._attr_is_on = stuck._attr_is_on = True
    entry = await setup_room(hass, clock, good, stuck)

    async def update():
        await light_control.async_update_lights_for_entry(hass, entry.entry_id)

    updates = [asyncio.create_task(update())]
    await asyncio.sleep(0.3)
    good.commands.clear()
    updates.append(asyncio.create_task(update()))
    await asyncio.sleep(0.3)
    stuck.release()
    await asyncio.gather(*updates)
    assert good.commands

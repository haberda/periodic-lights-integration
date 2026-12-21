"""Reports that lights send on their own, seen on ZHA groups, are not overrides.

A ZHA group updates again as each member answers, so a plain turn-on is followed by
more state writes before the integration's first command. During a transition ZHA
holds member reports back and refreshes afterwards, so the light arriving at the
target can be reported after the expected-change window.
"""
from homeassistant.core import Context
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.periodic_lights.const import DOMAIN

from .lights import FakeLight, add_fake_lights
from .test_manual_turn_on import LIGHT, overridden, step


async def setup_room(hass, freezer):
    (lamp,) = await add_fake_lights(hass, FakeLight("lamp"))
    entry = MockConfigEntry(
        domain=DOMAIN, title="Room", unique_id="Room",
        # A longer turn-on debounce than the default 0.3 s, so the test clock
        # reliably delivers the group's report before the first command.
        data={"name": "Room", "manual_lights": [LIGHT], "transition": 10, "debounce_delay": 2},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await step(hass, freezer, 20)
    assert entry.runtime_data["pl_override_detection_ready"] is True
    return lamp, entry


async def automation_turns_on(hass, freezer, lamp):
    """A plain turn-on with no user, then a report 60 ms later as the group's members answer."""
    await hass.services.async_call("light", "turn_on", {"entity_id": LIGHT}, context=Context(), blocking=True)
    await step(hass, freezer, 0.06)
    lamp.device_report(brightness=180)
    await step(hass, freezer, 0.06)


async def test_report_before_the_first_command_is_not_an_override(hass, freezer):
    lamp, entry = await setup_room(hass, freezer)
    await automation_turns_on(hass, freezer, lamp)
    assert entry.runtime_data["pl_turn_on_pending"] == {LIGHT}
    assert overridden(entry) == []

    for _ in range(30):  # past the turn-on debounce
        await step(hass, freezer)
    assert len(lamp.commands) == 2 and lamp.commands[1]["transition"] == 10
    assert overridden(entry) == []
    assert hass.states.get("sensor.room_lamp_adaptation").state == "adapting"


async def test_user_change_before_the_first_command_is_an_override(hass, freezer, hass_admin_user):
    lamp, entry = await setup_room(hass, freezer)
    await hass.services.async_call("light", "turn_on", {"entity_id": LIGHT}, context=Context(), blocking=True)
    await step(hass, freezer, 0.06)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": LIGHT, "brightness_pct": 30},
        context=Context(user_id=hass_admin_user.id), blocking=True,
    )
    await step(hass, freezer, 0.06)
    assert overridden(entry) == [LIGHT]


async def adapted(hass, freezer, lamp):
    """Turn on, let the 10 s command go out, then report the old level inside its window."""
    await automation_turns_on(hass, freezer, lamp)
    for _ in range(30):
        await step(hass, freezer)
    target = lamp.commands[1]
    lamp.device_report(brightness=180)  # held-back report from before the transition
    await step(hass, freezer, 1)
    return target


async def test_late_report_at_the_target_is_not_an_override(hass, freezer):
    lamp, entry = await setup_room(hass, freezer)
    target = await adapted(hass, freezer, lamp)
    await step(hass, freezer, 12)  # 13 s after the command, past its 12 s window
    lamp.device_report(brightness=target["brightness"], kelvin=target["color_temp_kelvin"] + 8)
    await step(hass, freezer)
    assert overridden(entry) == []
    assert hass.states.get("sensor.room_lamp_adaptation").state == "adapting"


async def test_late_report_away_from_the_target_is_an_override(hass, freezer):
    lamp, entry = await setup_room(hass, freezer)
    target = await adapted(hass, freezer, lamp)
    await step(hass, freezer, 12)
    lamp.device_report(brightness=min(255, target["brightness"] + 60))
    await step(hass, freezer)
    assert overridden(entry) == [LIGHT]


async def test_a_color_at_the_same_brightness_is_an_override(hass, freezer):
    lamp, entry = await setup_room(hass, freezer)
    target = await adapted(hass, freezer, lamp)
    await step(hass, freezer, 12)
    lamp.device_report(brightness=target["brightness"], kelvin=target["color_temp_kelvin"])
    await step(hass, freezer)
    assert overridden(entry) == []

    lamp.device_color((0.15, 0.06))
    await step(hass, freezer)
    attributes = hass.states.get(LIGHT).attributes
    assert attributes["color_mode"] == "xy" and attributes["color_temp_kelvin"] is None
    assert overridden(entry) == [LIGHT]

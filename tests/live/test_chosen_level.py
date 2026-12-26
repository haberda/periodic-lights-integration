"""Turning a light on at a chosen level with "Transition when light turns on" off."""
import pytest
from homeassistant.core import Context
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .lights import FakeLight
from .test_manual_turn_on import LIGHT, overridden, step
from .test_override_lifetime import setup_room


@pytest.fixture(params=["instant", "two_step"])
async def lamp(request):
    return FakeLight("lamp", report=request.param)


async def turn_on(hass, freezer, user=None, domain="light", target=LIGHT, **data):
    await hass.services.async_call(
        domain, "turn_on", {"entity_id": target, **data},
        context=Context(user_id=user.id if user else None), blocking=True,
    )
    for _ in range(10):
        await step(hass, freezer)


async def make(hass, freezer, lamp, **data):
    """A setup whose own brightness is always 80%."""
    entry = await setup_room(hass, freezer, lamp, min_brightness=80, max_brightness=80, **data)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.room_transition_when_light_turns_on"}, blocking=True
    )
    return entry


async def update(hass, freezer):
    for _ in range(3):
        await step(hass, freezer, 301)


@pytest.mark.parametrize("by_user", [True, False])
async def test_chosen_level_is_kept_until_the_light_is_off(hass, freezer, hass_admin_user, lamp, by_user):
    entry = await make(hass, freezer, lamp)
    await turn_on(hass, freezer, hass_admin_user if by_user else None, brightness_pct=20)
    await update(hass, freezer)
    assert hass.states.get(LIGHT).attributes["brightness"] == 51
    assert overridden(entry) == [LIGHT]

    await hass.services.async_call("light", "turn_off", {"entity_id": LIGHT}, blocking=True)
    await turn_on(hass, freezer, hass_admin_user)
    await update(hass, freezer)
    assert overridden(entry) == []
    assert hass.states.get(LIGHT).attributes["brightness"] == 204


async def test_plain_turn_on_is_adapted_by_the_next_update(hass, freezer, hass_admin_user, lamp):
    entry = await make(hass, freezer, lamp)
    await turn_on(hass, freezer, hass_admin_user, transition=1)
    assert overridden(entry) == []
    await update(hass, freezer)
    assert overridden(entry) == []
    assert hass.states.get(LIGHT).attributes["brightness"] == 204


async def test_level_chosen_through_a_group_or_scene_is_kept(hass, freezer, lamp):
    entry = await make(hass, freezer, lamp)
    group = MockConfigEntry(domain="group", title="All", options={
        "group_type": "light", "name": "All", "entities": [LIGHT], "hide_members": False, "all": False})
    group.add_to_hass(hass)
    assert await hass.config_entries.async_setup(group.entry_id)
    assert await async_setup_component(hass, "scene", {"scene": {
        "name": "Dim", "entities": {LIGHT: {"state": "on", "brightness": 51}}}})
    await hass.async_block_till_done()
    assert hass.states.get("light.all") and hass.states.get("scene.dim")
    for target in ({"target": "light.all", "brightness_pct": 20}, {"domain": "scene", "target": "scene.dim"}):
        await turn_on(hass, freezer, **target)
        await update(hass, freezer)
        assert overridden(entry) == [LIGHT]
        assert hass.states.get(LIGHT).attributes["brightness"] == 51
        await hass.services.async_call("light", "turn_off", {"entity_id": LIGHT}, blocking=True)
        await step(hass, freezer)
        assert overridden(entry) == []


async def test_a_choice_the_setup_does_not_control_is_no_override(hass, freezer, lamp):
    """Only color temperature is chosen, and the setup controls only brightness."""
    entry = await make(hass, freezer, lamp)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.room_color_temp_updates"}, blocking=True
    )
    await turn_on(hass, freezer, color_temp_kelvin=5000)
    await update(hass, freezer)
    assert overridden(entry) == []
    assert hass.states.get(LIGHT).attributes["brightness"] == 204


async def test_switch_on_still_adapts_a_chosen_level(hass, freezer, hass_admin_user, lamp):
    entry = await setup_room(hass, freezer, lamp, min_brightness=80, max_brightness=80)
    await turn_on(hass, freezer, hass_admin_user, brightness_pct=20)
    assert overridden(entry) == []
    assert hass.states.get(LIGHT).attributes["brightness"] == 204

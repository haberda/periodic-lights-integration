"""Per-light entities as lights join and leave a setup, setup renames, and clearing one override."""
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_capture_events

from .lights import FakeLight
from .test_manual_turn_on import LIGHT, overridden, step
from .test_override_lifetime import new_entry, setup_room, turn_on
from .test_updates import call, reload

PER_LIGHT = 6  # the sensor, four limits, and the button


def light_entities(hass, entry, name):
    """The registry entries for light.<name>."""
    return [
        item for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if f"_light_{name}_perlight_" in item.unique_id or f"_light.{name}_adaptation" in item.unique_id
    ]


async def test_removed_light_takes_its_entities_along(hass, freezer):
    # One light's ID starts with the other's.
    entry = await setup_room(hass, freezer, FakeLight("lamp"), FakeLight("lamp_two"))
    total = len(er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id))
    assert len(light_entities(hass, entry, "lamp")) == len(light_entities(hass, entry, "lamp_two")) == PER_LIGHT

    hass.config_entries.async_update_entry(entry, options={"manual_lights": [LIGHT]})
    await hass.async_block_till_done()
    await step(hass, freezer, 6)
    await hass.async_block_till_done()
    assert light_entities(hass, entry, "lamp_two") == []
    assert len(light_entities(hass, entry, "lamp")) == PER_LIGHT
    assert len(er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)) == total - PER_LIGHT
    assert hass.states.get("sensor.room_lamp_two_adaptation") is None


async def test_entities_follow_lights_in_and_out_of_an_area(hass, freezer, caplog):
    """Without a reload, as when a light is moved to another area."""
    kitchen = ar.async_get(hass).async_create("Kitchen")
    registry = er.async_get(hass)
    for name in ("one", "two"):
        registry.async_get_or_create("light", "demo", name, suggested_object_id=name,
                                     capabilities={"supported_color_modes": ["color_temp"]},
                                     original_name=name)
        hass.states.async_set(f"light.{name}", "off", {"supported_color_modes": ["color_temp"], "friendly_name": name})
    registry.async_update_entity("light.one", area_id=kitchen.id)
    entry = new_entry(hass, area_ids=[kitchen.id])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    async def move(area_id):
        registry.async_update_entity("light.two", area_id=area_id)
        await hass.async_block_till_done()
        await step(hass, freezer, 10)
        await hass.async_block_till_done()

    for _ in range(2):
        await move(kitchen.id)
        assert len(light_entities(hass, entry, "two")) == PER_LIGHT
        assert hass.states.get("sensor.room_two_adaptation").state == "light_off"
        await move(None)
        assert light_entities(hass, entry, "two") == []
        assert hass.states.get("sensor.room_two_adaptation") is None
    assert len(light_entities(hass, entry, "one")) == PER_LIGHT
    assert "does not generate unique IDs" not in caplog.text


async def test_renaming_a_setup_renames_its_device(hass, freezer):
    """Every entity must give the device the same name, or each load renames it back and forth."""
    entry = await setup_room(hass, freezer, FakeLight("lamp"))
    before = {item.entity_id for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}
    hass.config_entries.async_update_entry(entry, title="Den")
    await hass.async_block_till_done()

    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.name == "Den"
    assert hass.states.get("switch.room_boost").name == "Den Boost"
    after = {item.entity_id for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}
    assert after == before

    renames = async_capture_events(hass, dr.EVENT_DEVICE_REGISTRY_UPDATED)
    await reload(hass, entry)
    assert renames == []


async def test_clearing_one_lights_override(hass, freezer, hass_admin_user):
    lamp, other = FakeLight("lamp"), FakeLight("other")
    entry = await setup_room(hass, freezer, lamp, other, min_brightness=80, max_brightness=80)
    button = "button.room_lamp_clear_override"
    er.async_get(hass).async_update_entity(button, disabled_by=None)
    # Home Assistant reloads the setup by itself 30 seconds after an entity is enabled.
    await step(hass, freezer, 31)
    await hass.async_block_till_done()
    await step(hass, freezer, 20)
    entry.runtime_data["pl_stop_light_updates"]()
    for name in (LIGHT, "light.other"):
        await call(hass, "light", "turn_on", name)
    for _ in range(10):
        await step(hass, freezer)
    await turn_on(hass, freezer, hass_admin_user, brightness_pct=10)
    await step(hass, freezer, 10)
    for each in (lamp, other):
        each.device_report(brightness=30, kelvin=3300)
    assert overridden(entry) == [LIGHT, "light.other"]
    lamp.commands.clear()
    other.commands.clear()
    entries = async_capture_events(hass, "logbook_entry")

    await call(hass, "button", "press", button)
    await step(hass, freezer)
    assert overridden(entry) == ["light.other"]
    assert len(lamp.commands) == 1
    assert other.commands == []
    assert [event.data["entity_id"] for event in entries if "now controlling" in event.data["message"]] == [LIGHT]


async def test_clearing_does_not_turn_a_light_on(hass, freezer):
    lamp = FakeLight("lamp")
    entry = await setup_room(hass, freezer, lamp)
    er.async_get(hass).async_update_entity("button.room_lamp_clear_override", disabled_by=None)
    await reload(hass, entry)
    await call(hass, "button", "press", "button.room_lamp_clear_override")
    await step(hass, freezer)
    assert hass.states.get(LIGHT).state == "off"
    assert lamp.commands == []

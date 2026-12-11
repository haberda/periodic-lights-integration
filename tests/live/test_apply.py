"""Saving panel settings to a setup over the WebSocket API, inside a real Home Assistant."""
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.periodic_lights.const import DOMAIN

from .test_setup import make_entry, setup

async def apply(client, entry_id, settings, msg_id=1):
    await client.send_json({"id": msg_id, "type": f"{DOMAIN}/apply", "entry_id": entry_id, "settings": settings})
    return await client.receive_json()

async def test_saves_through_the_setup_entities_and_updates_once(hass, house, hass_ws_client, hass_admin_user):
    calls = async_mock_service(hass, "light", "turn_on")
    entry = make_entry(hass)
    await setup(hass, entry)
    await hass.async_block_till_done()
    calls.clear()
    client = await hass_ws_client(hass)

    msg = await apply(client, entry.entry_id, {
        "min_brightness": 10, "max_brightness": 60, "shaping_function": "triangular",
        "use_fixed_min_time": True, "fixed_min_time": "03:30", "color_temp_enabled": False,
        "separate_temperature_curve": True, "temperature_shaping_param": 2.5,
        "boost_active": True, "bedtime": True,
    })
    assert msg["success"], msg
    await hass.async_block_till_done()
    assert msg["result"]["skipped"] == []
    assert msg["result"]["changed"][0] == "separate_temperature_curve"
    assert set(msg["result"]["changed"]) == {
        "separate_temperature_curve", "min_brightness", "max_brightness", "shaping_function",
        "use_fixed_min_time", "fixed_min_time", "color_temp_enabled", "temperature_shaping_param",
    }

    data = entry.runtime_data
    assert (data["min_brightness"], data["max_brightness"]) == (10, 60)
    assert data["shaping_function"] == "triangular"
    assert data["fixed_min_time"] == "03:30:00" and data["use_fixed_min_time"] is True
    assert data["temperature_shaping_param"] == 2.5 and data["separate_temperature_curve"] is True
    assert data["color_temp_enabled"] is False
    # Boost and bedtime are states, not settings: neither is touched.
    assert hass.states.get("switch.dining_room_boost").state == "off"
    assert hass.states.get("switch.dining_room_bedtime").state == "off"

    # The entities hold the values, so they survive a restart, and the user made the change.
    state = hass.states.get("number.dining_room_maximum_brightness")
    assert float(state.state) == 60
    assert state.context.user_id == hass_admin_user.id
    assert hass.states.get("select.dining_room_shaping_function").state == "Triangular (linear)"
    assert hass.states.get("time.dining_room_fixed_minimum_time").state == "03:30:00"

    # Light updates were held until the end: one command for the lamp.
    assert len(calls) == 1
    assert "color_temp_kelvin" not in calls[0].data

    msg = await apply(client, entry.entry_id, {"min_brightness": 10, "shaping_function": "triangular"}, 2)
    assert msg["result"] == {"changed": [], "skipped": []}
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert "pl_applying_settings" not in entry.runtime_data

async def test_a_disabled_control_is_skipped(hass, house, hass_ws_client):
    entry = make_entry(hass)
    await setup(hass, entry)
    registry = er.async_get(hass)
    registry.async_update_entity("number.dining_room_minimum_brightness", disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    hass.states.async_remove("number.dining_room_minimum_brightness")
    client = await hass_ws_client(hass)

    msg = await apply(client, entry.entry_id, {"min_brightness": 5, "max_brightness": 50})
    assert msg["result"] == {"changed": ["max_brightness"], "skipped": ["min_brightness"]}

async def test_requires_an_administrator_and_a_loaded_setup(hass, house, hass_ws_client, hass_read_only_access_token):
    entry = make_entry(hass)
    await setup(hass, entry)
    reader = await hass_ws_client(hass, hass_read_only_access_token)
    msg = await apply(reader, entry.entry_id, {"max_brightness": 50})
    assert msg["error"]["code"] == "unauthorized"
    assert entry.runtime_data.get("max_brightness") != 50

    admin = await hass_ws_client(hass)
    assert (await apply(admin, "missing", {"max_brightness": 50}, 1))["error"]["code"] == "not_found"
    assert (await apply(admin, entry.entry_id, {"max_brightness": 500}, 2))["error"]["code"] == "invalid_format"


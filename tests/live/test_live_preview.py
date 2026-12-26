"""Live preview over the WebSocket API, inside a real Home Assistant."""
from datetime import timedelta

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service

from custom_components.periodic_lights.const import DOMAIN

from .lights import FakeLight
from .test_manual_turn_on import step
from .test_override_lifetime import setup_room
from .test_setup import make_entry, setup

PREVIEW = {"max_brightness": 20, "min_brightness": 20, "min_kelvin": 2200, "max_kelvin": 2200}


async def start(hass, client, entry, settings=PREVIEW, msg_id=1):
    await client.send_json({"id": msg_id, "type": f"{DOMAIN}/live_preview", "entry_id": entry.entry_id, "settings": settings})
    result = await client.receive_json()
    assert result["success"], result
    event = await client.receive_json()
    assert event == {"id": msg_id, "type": "event", "event": {"state": "active"}}
    await hass.async_block_till_done()


async def settle(hass, seconds=3):
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done()


def last(calls):
    return {k: v for k, v in calls[-1].data.items() if k != "entity_id"}


async def test_lights_follow_the_preview_and_return_when_it_stops(hass, house, hass_ws_client):
    calls = async_mock_service(hass, "light", "turn_on")
    entry = make_entry(hass, transition=5)
    await setup(hass, entry)
    await hass.async_block_till_done()
    calls.clear()
    client = await hass_ws_client(hass)

    await start(hass, client, entry)
    assert last(calls) == {"brightness_pct": 20, "color_temp_kelvin": 2200, "transition": 1.0}
    state = hass.states.get("sensor.dining_room_desired_brightness")
    assert float(state.state) == 20

    await client.send_json({"id": 2, "type": f"{DOMAIN}/live_preview/update", "entry_id": entry.entry_id,
                            "settings": {**PREVIEW, "max_brightness": 35, "min_brightness": 35}})
    assert (await client.receive_json())["success"]
    await settle(hass)
    assert last(calls)["brightness_pct"] == 35

    await client.send_json({"id": 3, "type": "unsubscribe_events", "subscription": 1})
    assert (await client.receive_json())["success"]
    await settle(hass)
    assert last(calls)["transition"] == 5
    assert last(calls)["brightness_pct"] != 35
    assert "pl_live_preview_settings" not in entry.runtime_data
    assert float(hass.states.get("sensor.dining_room_desired_brightness").state) != 35


async def test_closing_the_connection_ends_the_preview(hass, house, hass_ws_client):
    calls = async_mock_service(hass, "light", "turn_on")
    entry = make_entry(hass)
    await setup(hass, entry)
    client = await hass_ws_client(hass)
    await start(hass, client, entry)
    assert last(calls)["brightness_pct"] == 20

    await client.close()
    await settle(hass)
    assert "pl_live_preview" not in entry.runtime_data
    assert last(calls)["brightness_pct"] != 20


async def test_a_second_preview_replaces_the_first(hass, house, hass_ws_client):
    entry = make_entry(hass)
    await setup(hass, entry)
    first = await hass_ws_client(hass)
    second = await hass_ws_client(hass)
    await start(hass, first, entry)
    await start(hass, second, entry, {**PREVIEW, "max_brightness": 60})

    assert await first.receive_json() == {"id": 1, "type": "event", "event": {"state": "ended", "reason": "replaced"}}
    assert entry.runtime_data["pl_live_preview_settings"]["max_brightness"] == 60
    # The first connection can no longer change it.
    await first.send_json({"id": 2, "type": f"{DOMAIN}/live_preview/update", "entry_id": entry.entry_id, "settings": PREVIEW})
    msg = await first.receive_json()
    assert not msg["success"] and msg["error"]["code"] == "not_found"


async def test_unloading_the_setup_ends_the_preview(hass, house, hass_ws_client):
    entry = make_entry(hass)
    await setup(hass, entry)
    client = await hass_ws_client(hass)
    await start(hass, client, entry)

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await client.receive_json() == {"id": 1, "type": "event", "event": {"state": "ended", "reason": "unloaded"}}


async def test_requires_an_administrator_and_a_loaded_setup(hass, house, hass_ws_client, hass_read_only_access_token):
    entry = make_entry(hass)
    await setup(hass, entry)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    for msg_id, command in ((1, "live_preview"), (2, "live_preview/update")):
        await client.send_json({"id": msg_id, "type": f"{DOMAIN}/{command}", "entry_id": entry.entry_id, "settings": PREVIEW})
        msg = await client.receive_json()
        assert msg["error"]["code"] == "unauthorized", msg
    assert "pl_live_preview" not in entry.runtime_data

    admin = await hass_ws_client(hass)
    await admin.send_json({"id": 1, "type": f"{DOMAIN}/live_preview", "entry_id": "missing", "settings": PREVIEW})
    assert (await admin.receive_json())["error"]["code"] == "not_found"
    await admin.send_json({"id": 2, "type": f"{DOMAIN}/live_preview", "entry_id": entry.entry_id, "settings": {"bogus": 1}})
    assert (await admin.receive_json())["error"]["code"] == "invalid_format"


async def test_a_preview_at_zero_dims_lights_without_turning_them_off(hass, freezer, hass_ws_client):
    """A light that is off is left alone, so the end of the preview could not restore it."""
    lamp = FakeLight("lamp")
    lamp._attr_is_on, lamp._attr_brightness = True, 204
    entry = await setup_room(hass, freezer, lamp, min_brightness=80, max_brightness=80)
    client = await hass_ws_client(hass)

    await start(hass, client, entry, {**PREVIEW, "min_brightness": 0, "max_brightness": 0})
    assert hass.states.get("light.lamp").state == "on"
    assert hass.states.get("light.lamp").attributes["brightness"] == 3
    assert hass.states.get("sensor.room_lamp_adaptation").attributes["target_brightness_pct"] == 1

    await client.send_json({"id": 2, "type": "unsubscribe_events", "subscription": 1})
    assert (await client.receive_json())["success"]
    await step(hass, freezer, 5)
    assert hass.states.get("light.lamp").attributes["brightness"] == 204

    # Outside a preview, a setup at 0% still turns its lights off.
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.room_minimum_brightness", "value": 0}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.room_bedtime"}, blocking=True)
    await step(hass, freezer)
    assert hass.states.get("light.lamp").state == "off"

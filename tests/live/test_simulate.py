"""The periodic_lights/simulate WebSocket command inside a real Home Assistant."""
from datetime import datetime, timedelta

import pytest
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.periodic_lights.const import DOMAIN

from .test_setup import make_entry, setup

# Past dates, so they never take the "today" path.
SUMMER = "2025-06-21"
WINTER = "2025-12-21"


@pytest.fixture
async def loaded(hass):
    """Load the integration without a setup; the command is registered once for all."""
    assert await async_setup_component(hass, DOMAIN, {})


async def simulate(hass, hass_ws_client, **message):
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "periodic_lights/simulate", **message})
    return await client.receive_json()


async def test_simulates_a_loaded_setup_with_its_current_settings(hass, house, hass_ws_client):
    entry = make_entry(hass)
    await setup(hass, entry)
    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": "number.dining_room_shaping_parameter", "value": 2.5}, blocking=True,
    )

    msg = await simulate(hass, hass_ws_client, entry_id=entry.entry_id, date=SUMMER)

    assert msg["success"], msg
    result = msg["result"]
    assert result["date"] == SUMMER
    assert result["settings"]["shaping_param"] == 2.5
    assert len(result["points"]) == 24 * 12 + 1
    first, last = result["points"][0], result["points"][-1]
    assert datetime.fromisoformat(first["time"]).hour == 0
    assert datetime.fromisoformat(last["time"]).date().isoformat() == "2025-06-22"
    assert {"brightness_pct", "color_temp_kelvin", "desired_brightness", "turns_off"} <= first.keys()
    assert result["lights"] == ["light.living_lamp"]
    assert result["light_ranges"] == {}


async def test_overrides_apply_without_changing_the_setup(hass, house, hass_ws_client):
    entry = make_entry(hass)
    await setup(hass, entry)
    settings = {"max_brightness": 40, "shaping_function": "triangular", "bedtime": False}

    msg = await simulate(
        hass, hass_ws_client, entry_id=entry.entry_id, date=SUMMER, step_minutes=60,
        settings=settings,
    )

    assert msg["success"], msg
    points = msg["result"]["points"]
    assert len(points) == 25
    assert max(p["brightness_pct"] for p in points) <= 40
    assert msg["result"]["settings"]["shaping_function"] == "triangular"
    assert entry.runtime_data["max_brightness"] != 40
    assert entry.runtime_data["shaping_function"] == "gamma_sine"


async def test_without_an_entry_it_uses_defaults(hass, loaded, hass_ws_client):
    msg = await simulate(hass, hass_ws_client, date=SUMMER, settings={"bedtime": True})
    assert msg["success"], msg
    settings = msg["result"]["settings"]
    assert settings["shaping_function"] == "gamma_sine"
    assert settings["bedtime"] is True
    assert {p["brightness_pct"] for p in msg["result"]["points"]} == {settings["min_brightness"]}


async def test_sun_times_follow_the_date_and_location(hass, loaded, hass_ws_client):
    summer = (await simulate(hass, hass_ws_client, date=SUMMER))["result"]["sun"]
    winter = (await simulate(hass, hass_ws_client, date=WINTER))["result"]["sun"]
    assert datetime.fromisoformat(summer["sunrise"]).time() < datetime.fromisoformat(winter["sunrise"]).time()
    assert datetime.fromisoformat(summer["sunset"]).time() > datetime.fromisoformat(winter["sunset"]).time()
    assert datetime.fromisoformat(summer["sunset"]).date().isoformat() == SUMMER

    # Without a sunrise, as near the pole in June, use six hours either side of solar noon.
    hass.config.latitude = 85
    polar = (await simulate(hass, hass_ws_client, date=SUMMER))["result"]["sun"]
    rise, midday, sunset = (datetime.fromisoformat(polar[key]) for key in ("sunrise", "midday", "sunset"))
    assert midday - rise == sunset - midday == timedelta(hours=6)
    # Solar noon depends on the longitude, not the latitude.
    assert abs(midday - datetime.fromisoformat(summer["midday"])) < timedelta(minutes=2)


async def test_today_uses_the_cycle_live_control_uses(hass, loaded, hass_ws_client):
    # sun.sun is not set up here, so live control falls back to 6:00 to 18:00.
    msg = await simulate(hass, hass_ws_client)
    assert msg["success"], msg
    assert datetime.fromisoformat(msg["result"]["sun"]["sunrise"]).strftime("%H:%M") == "06:00"


async def test_daylight_saving_day_has_its_real_length(hass, loaded, hass_ws_client):
    msg = await simulate(hass, hass_ws_client, date="2025-03-09")
    assert len(msg["result"]["points"]) == 23 * 12 + 1


async def test_rejects_unknown_setups_lights_and_settings(hass, house, hass_ws_client):
    entry = make_entry(hass)
    await setup(hass, entry)
    for message, code in (
        ({"entry_id": "missing"}, "not_found"),
        ({"entry_id": entry.entry_id, "light_id": "light.kitchen_lamp"}, "not_found"),
        ({"light_id": "light.living_lamp"}, "not_found"),
        ({"settings": {"shaping_function": "square"}}, "invalid_format"),
        ({"settings": {"max_brightness": 101}}, "invalid_format"),
        ({"settings": {"lights": ["light.kitchen_lamp"]}}, "invalid_format"),
        ({"step_minutes": 0}, "invalid_format"),
    ):
        msg = await simulate(hass, hass_ws_client, **message)
        assert not msg["success"], message
        assert msg["error"]["code"] == code, message


async def test_light_id_applies_that_lights_own_range(hass, house, hass_ws_client):
    entry = make_entry(hass)
    await setup(hass, entry)
    entry.runtime_data["light_settings"]["light.living_lamp"] = {"max_brightness": 30}

    msg = await simulate(
        hass, hass_ws_client, entry_id=entry.entry_id, light_id="light.living_lamp", date=SUMMER
    )

    assert msg["success"], msg
    assert max(p["brightness_pct"] for p in msg["result"]["points"]) == 30
    assert msg["result"]["light_ranges"] == {"max_brightness": 30}


async def test_setups_lists_loaded_entries_with_their_lights(hass, house, hass_ws_client):
    def entry(title, lights):
        result = MockConfigEntry(
            domain=DOMAIN, title=title, unique_id=title,
            data={"name": title, "manual_lights": lights, "transition": 0},
        )
        result.add_to_hass(hass)
        return result

    dining = make_entry(hass)
    await setup(hass, dining)
    hallway = entry("Hallway", ["light.kitchen_lamp"])
    await setup(hass, hallway)
    await hass.config_entries.async_unload(hallway.entry_id)
    attic = entry("attic", ["light.living_ceiling"])
    await setup(hass, attic)

    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/setups"})
    msg = await client.receive_json()

    assert msg["success"], msg
    # Sorted by title; an unloaded setup is left out.
    assert msg["result"] == [
        {"entry_id": attic.entry_id, "title": attic.title, "lights": ["light.living_ceiling"]},
        {"entry_id": dining.entry_id, "title": dining.title, "lights": ["light.living_lamp"]},
    ]

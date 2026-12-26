"""WebSocket commands for the Periodic Lights frontend."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_BEDTIME,
    ATTR_BOOST_ACTIVE,
    ATTR_BOOST_SHAPING_FUNCTION,
    ATTR_BOOST_SHAPING_PARAM,
    ATTR_BOOST_UNTIL,
    ATTR_BRIGHTNESS_ENABLED,
    ATTR_COLOR_TEMP_ENABLED,
    ATTR_FIXED_MIN_TIME,
    ATTR_LIGHT_SETTINGS,
    ATTR_SHAPING_FUNCTION,
    ATTR_SHAPING_PARAM,
    ATTR_USE_FIXED_MIN_TIME,
    CONF_LIGHTS,
    CONF_MAX_BRIGHTNESS,
    CONF_MAX_KELVIN,
    CONF_MIN_BRIGHTNESS,
    CONF_MIN_KELVIN,
    DOMAIN,
    SHAPING_FUNCTIONS,
)
from .light_state import supported_kelvin_range
from .live_preview import (
    async_start_live_preview,
    async_stop_live_preview,
    async_update_live_preview,
)
from .settings_apply import SetupNotCreated, async_apply_settings, async_create_setup
from .simulation import public_settings, simulate_day, simulation_settings
from .solar_curve import solar_cycle_for_date
from .temperature_curve import KEYS as TEMPERATURE_KEYS
from .temperature_curve import SEPARATE

# Same limits as the setup's number entities.
_BRIGHTNESS = vol.All(vol.Coerce(float), vol.Range(min=0, max=100))
_KELVIN = vol.All(vol.Coerce(float), vol.Range(min=1500, max=6500))
_SHAPE = vol.In(SHAPING_FUNCTIONS)
_SHAPE_PARAM = vol.All(vol.Coerce(float), vol.Range(min=0.1, max=5))
_FIXED_TIME = vol.All(cv.time, lambda value: value.strftime("%H:%M:%S"))

SETTINGS_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_MIN_BRIGHTNESS): _BRIGHTNESS,
        vol.Optional(CONF_MAX_BRIGHTNESS): _BRIGHTNESS,
        vol.Optional(CONF_MIN_KELVIN): _KELVIN,
        vol.Optional(CONF_MAX_KELVIN): _KELVIN,
        vol.Optional(ATTR_SHAPING_FUNCTION): _SHAPE,
        vol.Optional(ATTR_SHAPING_PARAM): _SHAPE_PARAM,
        vol.Optional(ATTR_USE_FIXED_MIN_TIME): cv.boolean,
        vol.Optional(ATTR_FIXED_MIN_TIME): _FIXED_TIME,
        vol.Optional(SEPARATE): cv.boolean,
        vol.Optional(TEMPERATURE_KEYS[ATTR_SHAPING_FUNCTION]): _SHAPE,
        vol.Optional(TEMPERATURE_KEYS[ATTR_SHAPING_PARAM]): _SHAPE_PARAM,
        vol.Optional(TEMPERATURE_KEYS[ATTR_USE_FIXED_MIN_TIME]): cv.boolean,
        vol.Optional(TEMPERATURE_KEYS[ATTR_FIXED_MIN_TIME]): _FIXED_TIME,
        vol.Optional(ATTR_BRIGHTNESS_ENABLED): cv.boolean,
        vol.Optional(ATTR_COLOR_TEMP_ENABLED): cv.boolean,
        vol.Optional(ATTR_BEDTIME): cv.boolean,
        vol.Optional(ATTR_BOOST_ACTIVE): cv.boolean,
        # An ISO time, or null for a boost with no end.
        vol.Optional(ATTR_BOOST_UNTIL): vol.Any(
            None, vol.All(cv.datetime, lambda value: dt_util.as_utc(value).timestamp())
        ),
        vol.Optional(ATTR_BOOST_SHAPING_FUNCTION): _SHAPE,
        vol.Optional(ATTR_BOOST_SHAPING_PARAM): _SHAPE_PARAM,
    }
)


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register the integration's WebSocket commands once per Home Assistant."""
    websocket_api.async_register_command(hass, ws_setups)
    websocket_api.async_register_command(hass, ws_simulate)
    websocket_api.async_register_command(hass, ws_live_preview)
    websocket_api.async_register_command(hass, ws_live_preview_update)
    websocket_api.async_register_command(hass, ws_apply)
    websocket_api.async_register_command(hass, ws_create)


def _loaded_entry_data(hass: HomeAssistant, entry_id: str) -> dict[str, Any] | None:
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        return None
    data = getattr(entry, "runtime_data", None)
    return data if isinstance(data, dict) else None


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/setups"})
@callback
def ws_setups(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """List the loaded setups and their lights, sorted by title."""
    setups = [
        {"entry_id": entry.entry_id, "title": entry.title, "lights": list(data.get(CONF_LIGHTS, []))}
        for entry in hass.config_entries.async_entries(DOMAIN)
        if (data := _loaded_entry_data(hass, entry.entry_id)) is not None
    ]
    connection.send_result(msg["id"], sorted(setups, key=lambda setup: setup["title"].casefold()))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/simulate",
        # Start from a loaded setup's current settings; without it, from defaults.
        vol.Optional("entry_id"): str,
        # Apply one of that setup's lights' own ranges.
        vol.Optional("light_id"): cv.entity_id,
        # A local date; defaults to today.
        vol.Optional("date"): cv.date,
        vol.Optional("step_minutes", default=5): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=60)
        ),
        vol.Optional("settings", default=dict): SETTINGS_SCHEMA,
    }
)
@callback
def ws_simulate(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return a day of curve values and light targets; nothing is sent to lights."""
    entry_id = msg.get("entry_id")
    light_id = msg.get("light_id")
    base = None
    if entry_id is not None:
        base = _loaded_entry_data(hass, entry_id)
        if base is None:
            connection.send_error(
                msg["id"], websocket_api.ERR_NOT_FOUND, f"No loaded {DOMAIN} entry {entry_id}"
            )
            return
    if light_id is not None and (base is None or light_id not in base.get(CONF_LIGHTS, [])):
        connection.send_error(
            msg["id"], websocket_api.ERR_NOT_FOUND, f"{light_id} is not a light of this entry"
        )
        return

    settings = simulation_settings(base, msg["settings"], light_id)
    day = msg.get("date") or dt_util.now().date()
    cycle = solar_cycle_for_date(hass, day)
    day_start = dt_util.start_of_local_day(day)
    day_end = dt_util.start_of_local_day(day + timedelta(days=1))
    points = simulate_day(
        settings, day_start, day_end, cycle, timedelta(minutes=msg["step_minutes"]), light_id,
        supported_kelvin_range(hass.states.get(light_id)) if light_id is not None else None,
    )
    connection.send_result(
        msg["id"],
        {
            "date": day.isoformat(),
            "entry_id": entry_id,
            "light_id": light_id,
            "settings": public_settings(settings),
            # The setup's lights, and the chosen light's own ranges, if any.
            "lights": list(base.get(CONF_LIGHTS, [])) if base is not None else [],
            "light_ranges": dict(settings.get(ATTR_LIGHT_SETTINGS, {}).get(light_id) or {}),
            "sun": {
                "sunrise": cycle.sunrise.isoformat(),
                "sunset": cycle.sunset.isoformat(),
                "midday": cycle.midday.isoformat(),
                "night_midpoint": cycle.night_midpoint.isoformat(),
            },
            "points": points,
        },
    )


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/live_preview",
        vol.Required("entry_id"): str,
        vol.Required("settings"): SETTINGS_SCHEMA,
    }
)
@callback
def ws_live_preview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Make a setup's lights follow these settings while the subscription lasts.

    Unsubscribing, or closing the connection, ends the preview and restores the
    setup's own values. The subscriber gets {"state": "ended", "reason": ...} if
    the preview ends any other way: "replaced" by another preview, or "unloaded".
    """
    entry_id = msg["entry_id"]
    if _loaded_entry_data(hass, entry_id) is None:
        connection.send_error(
            msg["id"], websocket_api.ERR_NOT_FOUND, f"No loaded {DOMAIN} entry {entry_id}"
        )
        return

    @callback
    def on_end(reason: str) -> None:
        connection.subscriptions.pop(msg["id"], None)
        connection.send_message(
            websocket_api.event_message(msg["id"], {"state": "ended", "reason": reason})
        )

    @callback
    def unsubscribe() -> None:
        async_stop_live_preview(hass, entry_id, connection)

    # The connection owns the preview, so its update commands can change it.
    async_start_live_preview(hass, entry_id, msg["settings"], connection, on_end)
    connection.subscriptions[msg["id"]] = unsubscribe
    connection.send_result(msg["id"])
    connection.send_message(websocket_api.event_message(msg["id"], {"state": "active"}))


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/live_preview/update",
        vol.Required("entry_id"): str,
        vol.Required("settings"): SETTINGS_SCHEMA,
    }
)
@callback
def ws_live_preview_update(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Change the settings of this connection's preview of a setup."""
    if not async_update_live_preview(hass, msg["entry_id"], msg["settings"], connection):
        connection.send_error(
            msg["id"], websocket_api.ERR_NOT_FOUND, "This connection has no live preview of that entry"
        )
        return
    connection.send_result(msg["id"])


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/apply",
        vol.Required("entry_id"): str,
        vol.Required("settings"): SETTINGS_SCHEMA,
    }
)
@websocket_api.async_response
async def ws_apply(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Save settings to a setup through its control entities.

    Boost and bedtime in the settings are ignored: they are states, not settings.
    The result lists the settings that `changed` and those `skipped` because their
    entity is missing or disabled. Settings already equal to the setup's are left out.
    """
    entry_id = msg["entry_id"]
    if _loaded_entry_data(hass, entry_id) is None:
        connection.send_error(
            msg["id"], websocket_api.ERR_NOT_FOUND, f"No loaded {DOMAIN} entry {entry_id}"
        )
        return
    try:
        result = await async_apply_settings(hass, entry_id, msg["settings"], connection.context(msg))
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "apply_failed", str(err))
        return
    connection.send_result(msg["id"], result)


# Why the config flow did not create a setup, for the panel to show.
CREATE_ERRORS = {
    "no_lights": "None of these lights can be adapted. Lights that only switch on and off are skipped.",
    "min_brightness_greater_than_max": "Minimum brightness cannot be greater than maximum brightness.",
    "min_kelvin_greater_than_max": "Minimum color temperature cannot be greater than maximum color temperature.",
    "already_configured": "A setup with this name already exists.",
}


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/create",
        vol.Required("name"): vol.All(str, vol.Strip, vol.Length(min=1)),
        vol.Required("lights"): vol.All([cv.entity_id], vol.Length(min=1)),
        vol.Required("settings"): SETTINGS_SCHEMA,
    }
)
@websocket_api.async_response
async def ws_create(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Create a setup for these lights with the config flow, then save the settings to it.

    The result has the new `entry_id` and, as for apply, the settings `changed` and
    `skipped`. If the flow refuses, the error code is its reason, such as `no_lights`
    or `already_configured`.
    """
    try:
        entry_id, applied = await async_create_setup(
            hass, msg["name"], msg["lights"], msg["settings"], connection.context(msg)
        )
    except SetupNotCreated as err:
        connection.send_error(msg["id"], err.code, CREATE_ERRORS.get(err.code, err.code))
        return
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "apply_failed", str(err))
        return
    connection.send_result(msg["id"], {"entry_id": entry_id, **applied})

"""Apply settings from the panel to a setup through the setup's own control entities.

Each setting is changed by calling its entity's action, so the value is restored after
a restart, shows in the logbook as the user's change, and has the same side effects as
changing it by hand. Light updates are held until every setting is in, then one forced
update sends the result.
"""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import (
    ATTR_APPLYING_SETTINGS,
    ATTR_BOOST_SHAPING_FUNCTION,
    ATTR_BOOST_SHAPING_PARAM,
    ATTR_BRIGHTNESS_ENABLED,
    ATTR_COLOR_TEMP_ENABLED,
    ATTR_FIXED_MIN_TIME,
    ATTR_SHAPING_FUNCTION,
    ATTR_SHAPING_PARAM,
    ATTR_USE_FIXED_MIN_TIME,
    CONF_MAX_BRIGHTNESS,
    CONF_MAX_KELVIN,
    CONF_MIN_BRIGHTNESS,
    CONF_MIN_KELVIN,
    DOMAIN,
)
from .light_control import async_update_lights_for_entry
from .runtime import get_entry_data
from .simulation import public_settings, simulation_settings
from .temperature_curve import KEYS as TEMPERATURE_KEYS
from .temperature_curve import SEPARATE
from .temperature_entities import OPTIONS as SHAPING_LABELS

# Saved settings and the platform of the entity that holds each one. The entity's
# unique ID ends in the key. The separate-curve switch comes first: turning it on
# copies the shared curve into the temperature settings, which are set after it.
# Boost and bedtime are states, not settings, so they are never applied. The temperature
# settings are applied only with the separate curve on: setting one marks the curve as
# initialized, and turning the curve on later would then keep it instead of copying the
# shared curve.
APPLY_PLATFORMS: dict[str, str] = {
    SEPARATE: "switch",
    CONF_MIN_BRIGHTNESS: "number",
    CONF_MAX_BRIGHTNESS: "number",
    CONF_MIN_KELVIN: "number",
    CONF_MAX_KELVIN: "number",
    ATTR_SHAPING_FUNCTION: "select",
    ATTR_SHAPING_PARAM: "number",
    ATTR_USE_FIXED_MIN_TIME: "switch",
    ATTR_FIXED_MIN_TIME: "time",
    TEMPERATURE_KEYS[ATTR_SHAPING_FUNCTION]: "select",
    TEMPERATURE_KEYS[ATTR_SHAPING_PARAM]: "number",
    TEMPERATURE_KEYS[ATTR_USE_FIXED_MIN_TIME]: "switch",
    TEMPERATURE_KEYS[ATTR_FIXED_MIN_TIME]: "time",
    ATTR_BRIGHTNESS_ENABLED: "switch",
    ATTR_COLOR_TEMP_ENABLED: "switch",
    ATTR_BOOST_SHAPING_FUNCTION: "select",
    ATTR_BOOST_SHAPING_PARAM: "number",
}


TEMPERATURE_SETTINGS = frozenset(TEMPERATURE_KEYS.values())


def _service_call(platform: str, value: Any) -> tuple[str, dict[str, Any]]:
    if platform == "switch":
        return ("turn_on" if value else "turn_off"), {}
    if platform == "select":
        return "select_option", {"option": SHAPING_LABELS[value]}
    if platform == "time":
        return "set_value", {"time": value}
    return "set_value", {"value": value}


def _current(data: dict[str, Any]) -> dict[str, Any]:
    return public_settings(simulation_settings(data, {}))


async def async_apply_settings(
    hass: HomeAssistant, entry_id: str, settings: dict[str, Any], context: Context | None
) -> dict[str, list[str]]:
    """Save the settings that differ from the setup's; return what changed and what could not.

    A setting whose entity is missing or disabled is skipped. A failed action stops
    the apply and raises; the settings before it stay changed.
    """
    data = get_entry_data(hass, entry_id)
    if data is None:
        raise KeyError(entry_id)
    registry = er.async_get(hass)
    changed: list[str] = []
    skipped: list[str] = []
    data[ATTR_APPLYING_SETTINGS] = True
    try:
        for key, platform in APPLY_PLATFORMS.items():
            if key not in settings:
                continue
            value = settings[key]
            if key in TEMPERATURE_SETTINGS and not data.get(SEPARATE, False):
                continue
            # Read again each time: the separate-curve switch changes other settings.
            if _current(data).get(key) == value:
                continue
            entity_id = registry.async_get_entity_id(platform, DOMAIN, f"{DOMAIN}_{entry_id}_{key}")
            if entity_id is None or hass.states.get(entity_id) is None:
                skipped.append(key)
                continue
            service, service_data = _service_call(platform, value)
            await hass.services.async_call(
                platform,
                service,
                {"entity_id": entity_id, **service_data},
                blocking=True,
                context=context,
            )
            changed.append(key)
        # Let updates the entities started see that light updates are held.
        await asyncio.sleep(0)
    finally:
        if get_entry_data(hass, entry_id) is data:
            data.pop(ATTR_APPLYING_SETTINGS, None)
    if changed and get_entry_data(hass, entry_id) is data:
        await async_update_lights_for_entry(hass, entry_id, force=True)
    return {"changed": changed, "skipped": skipped}

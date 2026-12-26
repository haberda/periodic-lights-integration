"""Sample a day of targets with the functions live control uses, without sending anything."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from .boost import boost_active, effective_settings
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
    CONF_MAX_BRIGHTNESS,
    CONF_MAX_KELVIN,
    CONF_MIN_BRIGHTNESS,
    CONF_MIN_KELVIN,
    DEFAULT_BOOST_SHAPING_FUNCTION,
    DEFAULT_BOOST_SHAPING_PARAM,
    DEFAULT_MAX_BRIGHTNESS,
    DEFAULT_MAX_KELVIN,
    DEFAULT_MIN_BRIGHTNESS,
    DEFAULT_MIN_KELVIN,
    DEFAULT_SHAPING_FUNCTION,
    DEFAULT_SHAPING_PARAM,
)
from .curve_model import curve_at, fixed_seconds
from .light_control import light_targets
from .solar_curve import SolarCycle
from .temperature_curve import DEFAULTS as TEMPERATURE_DEFAULTS
from .temperature_curve import KEYS as TEMPERATURE_KEYS
from .temperature_curve import SEPARATE

# Every setting that changes the schedule, with the value used when it is unset.
SETTING_DEFAULTS: dict[str, Any] = {
    CONF_MIN_BRIGHTNESS: DEFAULT_MIN_BRIGHTNESS,
    CONF_MAX_BRIGHTNESS: DEFAULT_MAX_BRIGHTNESS,
    CONF_MIN_KELVIN: DEFAULT_MIN_KELVIN,
    CONF_MAX_KELVIN: DEFAULT_MAX_KELVIN,
    ATTR_SHAPING_FUNCTION: DEFAULT_SHAPING_FUNCTION,
    ATTR_SHAPING_PARAM: DEFAULT_SHAPING_PARAM,
    ATTR_USE_FIXED_MIN_TIME: False,
    ATTR_FIXED_MIN_TIME: "00:00:00",
    SEPARATE: False,
    ATTR_BRIGHTNESS_ENABLED: True,
    ATTR_COLOR_TEMP_ENABLED: True,
    ATTR_BEDTIME: False,
    ATTR_BOOST_ACTIVE: False,
    ATTR_BOOST_UNTIL: None,
    ATTR_BOOST_SHAPING_FUNCTION: DEFAULT_BOOST_SHAPING_FUNCTION,
    ATTR_BOOST_SHAPING_PARAM: DEFAULT_BOOST_SHAPING_PARAM,
}
# The separate temperature settings have no default of their own: while unset, the
# temperature curve uses the shared value, as live control does.
SETTING_KEYS = (*SETTING_DEFAULTS, *TEMPERATURE_KEYS.values())
FIXED_TIME_KEYS = (ATTR_FIXED_MIN_TIME, TEMPERATURE_KEYS[ATTR_FIXED_MIN_TIME])


def simulation_settings(
    base: dict[str, Any] | None, overrides: dict[str, Any], light_id: str | None = None
) -> dict[str, Any]:
    """Return a detached settings snapshot: defaults, then a setup's values, then overrides."""
    settings = dict(SETTING_DEFAULTS)
    if base is not None:
        settings.update({key: base[key] for key in SETTING_KEYS if key in base})
        if light_id is not None:
            own = base.get(ATTR_LIGHT_SETTINGS, {}).get(light_id)
            if own:
                settings[ATTR_LIGHT_SETTINGS] = {light_id: dict(own)}
    settings.update(overrides)
    return settings


def target_at(
    settings: dict[str, Any], at: datetime, cycle: SolarCycle, light_id: str | None = None,
    kelvin_range: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Return the curve and the command values a light would get at a local time."""
    timestamp = at.timestamp()
    effective = effective_settings(settings, timestamp)
    point = curve_at(effective, at, cycle)
    brightness_pct, kelvin = light_targets(
        effective, light_id, point.shaped, point.temperature_shaped, kelvin_range
    )
    return {
        "time": at.isoformat(),
        "phase": round(point.phase, 4),
        "shaped": round(point.shaped, 4),
        "temperature_shaped": round(point.temperature_shaped, 4),
        # What the desired-value sensors show; ignores bedtime and disabled controls.
        "desired_brightness": round(point.brightness, 2),
        "desired_color_temp": round(point.kelvin, 2),
        # What a light update would send; None when that control is off.
        "brightness_pct": brightness_pct,
        "color_temp_kelvin": kelvin,
        "turns_off": brightness_pct is not None and brightness_pct < 1,
        "boost": boost_active(settings, timestamp),
    }


def simulate_day(
    settings: dict[str, Any],
    day_start: datetime,
    day_end: datetime,
    cycle: SolarCycle,
    step: timedelta,
    light_id: str | None = None,
    kelvin_range: tuple[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Sample from local midnight to the next, stepping in real time across DST."""
    points = []
    at = day_start.astimezone(UTC)
    finish = day_end.astimezone(UTC)
    while at <= finish:
        points.append(target_at(settings, at.astimezone(day_start.tzinfo), cycle, light_id, kelvin_range))
        at += step
    return points


def public_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Return the simulated settings in the form the WebSocket command accepts."""
    result = {key: settings.get(key, default) for key, default in SETTING_DEFAULTS.items()}
    for shared, separate in TEMPERATURE_KEYS.items():
        result[separate] = settings.get(
            separate, settings.get(shared, TEMPERATURE_DEFAULTS[shared])
        )
    for key in FIXED_TIME_KEYS:
        seconds = int(fixed_seconds(result[key])) % 86400
        result[key] = f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
    until = result[ATTR_BOOST_UNTIL]
    if until is not None:
        result[ATTR_BOOST_UNTIL] = dt_util.utc_from_timestamp(float(until)).isoformat()
    return result

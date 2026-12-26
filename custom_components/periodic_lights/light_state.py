"""Read brightness, color temperature, and color from light states, and compare them."""

from __future__ import annotations

import math
from typing import Any

from homeassistant.util import color as color_util

BRIGHTNESS_TOLERANCE = 2  # percent
KELVIN_TOLERANCE = 75
# Distances in CIE xy. Whites from 2000 K to 6500 K span about 0.23.
COLOR_CHANGE = 0.01  # smaller differences are rounding
COLOR_TOLERANCE = 0.1  # a light's own rendering of a white stays within this

NO_STATE = ("unavailable", "unknown")
_COLOR_MODES = frozenset({"hs", "xy", "rgb", "rgbw", "rgbww"})


def brightness_pct(state) -> int | None:
    """Best-effort brightness percent from HA state (0-255 brightness)."""
    if state is None:
        return None
    bri = state.attributes.get("layered_lights_control_brightness", state.attributes.get("brightness"))
    if bri is None:
        return None
    try:
        bri_i = int(bri)
    except (TypeError, ValueError):
        return None
    return round((bri_i / 255.0) * 100.0)


def color_temp_kelvin(state) -> int | None:
    """Best-effort color temp in Kelvin from HA state.

    Some lights expose:
      - color_temp_kelvin (preferred)
      - color_temp (mireds)  -> convert to kelvin via 1e6 / mired
    """
    if state is None:
        return None
    a = state.attributes

    k = a.get("layered_lights_control_kelvin", a.get("color_temp_kelvin"))
    if k is not None:
        try:
            return round(float(k))
        except (TypeError, ValueError):
            return None

    mired = a.get("color_temp")
    if mired is None:
        return None

    try:
        m = float(mired)
        if m <= 0:
            return None
        return round(1_000_000.0 / m)
    except (TypeError, ValueError):
        return None


def supported_kelvin_range(state) -> tuple[int, int] | None:
    """The color temperatures a light says it supports, or None if it does not say."""
    if state is None:
        return None
    try:
        low = round(float(state.attributes.get("min_color_temp_kelvin")))
        high = round(float(state.attributes.get("max_color_temp_kelvin")))
    except (TypeError, ValueError):
        return None
    return (low, high) if 0 < low <= high else None


def in_color_mode(state) -> bool:
    """Return whether the light reports a color, and so has no color temperature."""
    return state is not None and state.attributes.get("color_mode") in _COLOR_MODES


def color_xy(state) -> tuple[float, float] | None:
    """The color of a light in a color mode; Home Assistant gives xy for all of them."""
    if not in_color_mode(state):
        return None
    try:
        x, y = state.attributes.get("xy_color")
        return float(x), float(y)
    except (TypeError, ValueError):
        return None


def color_changed(old_state, new_state) -> bool:
    """Return whether a light that stays in a color mode changed its color.

    Moving between a color and a white shows as a color temperature change instead.
    """
    old, new = color_xy(old_state), color_xy(new_state)
    return old is not None and new is not None and math.dist(old, new) > COLOR_CHANGE


def color_is_expected(old_state, new_state, target_kelvin: float | None) -> bool:
    """Return whether a color could be the light's rendering of the white last sent.

    Lights without a color temperature mode show whites as colors, and report them with
    their own rounding and limits. With nothing sent yet, compare with the color before.
    """
    new = color_xy(new_state)
    if target_kelvin:
        reference = color_util.color_hs_to_xy(*color_util.color_temperature_to_hs(target_kelvin))
    else:
        reference = color_xy(old_state)
    return new is not None and reference is not None and math.dist(new, reference) <= COLOR_TOLERANCE


def light_values(state) -> dict[str, Any]:
    """The values that tell whether a light is still as someone left it, as JSON data."""
    mode = state.attributes.get("color_mode") if state is not None else None
    xy = color_xy(state)
    return {
        "brightness_pct": brightness_pct(state),
        "color_temp_kelvin": color_temp_kelvin(state),
        "in_color": None if mode is None else in_color_mode(state),
        "xy_color": list(xy) if xy is not None else None,
    }


def has_values(state, saved: dict[str, Any] | None) -> bool:
    """Return whether a light still has the saved values.

    Values missing on either side do not count as a difference: a ZHA group has none
    until its members report.
    """
    if not saved:
        return True
    current = light_values(state)

    def known(key: str) -> bool:
        return saved.get(key) is not None and current[key] is not None

    if known("in_color") and saved["in_color"] != current["in_color"]:
        return False
    for key, tolerance in (("brightness_pct", BRIGHTNESS_TOLERANCE), ("color_temp_kelvin", KELVIN_TOLERANCE)):
        if known(key) and abs(saved[key] - current[key]) > tolerance:
            return False
    return not (known("xy_color") and math.dist(saved["xy_color"], current["xy_color"]) > COLOR_CHANGE * 2)

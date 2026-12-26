from __future__ import annotations

import asyncio
from collections.abc import Collection
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components import logbook
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_APPLYING_SETTINGS,
    ATTR_CHOSEN_LEVELS,
    ATTR_TURN_ON_PENDING_UNTIL,
    ATTR_TURN_ON_PENDING,
    ATTR_FAILED_LIGHTS,
    COMMAND_TIMEOUT,
    ATTR_OVERRIDDEN_LIGHTS,
    ATTR_EXPECTED_CHANGES,
    ATTR_LAST_APPLIED,
    ATTR_LAST_COMMAND_SENT,
    ATTR_RESTORING,
    ATTR_UPDATE_GENERATION,
    ATTR_UPDATE_HELD,
    ATTR_UPDATE_TASKS,
    DOMAIN,
    CONF_LIGHTS,
    CONF_MIN_BRIGHTNESS,
    CONF_MAX_BRIGHTNESS,
    CONF_MIN_KELVIN,
    CONF_MAX_KELVIN,
    CONF_TRANSITION,
    ATTR_ENABLED,
    ATTR_BRIGHTNESS_ENABLED,
    ATTR_COLOR_TEMP_ENABLED,
    ATTR_SPLIT_SERVICE_CALLS,
    ATTR_BEDTIME,
    ATTR_LIGHT_SETTINGS,
    ATTR_LAST_LIGHT_UPDATE,
    ATTR_LIVE_PREVIEW_SETTINGS,
    ATTR_SHAPING_PARAM,
    ATTR_SHAPING_FUNCTION,
    DEFAULT_MIN_BRIGHTNESS,
    DEFAULT_MAX_BRIGHTNESS,
    DEFAULT_MIN_KELVIN,
    DEFAULT_MAX_KELVIN,
    DEFAULT_TRANSITION,
    DEFAULT_SHAPING_PARAM,
    DEFAULT_SHAPING_FUNCTION,
    LIVE_PREVIEW_MAX_TRANSITION,
    SIGNAL_UPDATE_SENSORS,
    SIGNAL_REFRESH_ENTITIES,
)
from .runtime import all_entry_data, get_entry_data
from .boost import effective_settings
from .curve_math import apply_shaping, map_pct_to_range
from .solar_curve import daily_pct

from .curve_model import curve_at
from .light_state import supported_kelvin_range

from .temperature_curve import temperature_curve_settings

_LOGGER = logging.getLogger(__name__)

def _compute_phase_with_optional_override(hass, entry_data):
    _, cycle = daily_pct(hass)
    point = curve_at(entry_data, dt_util.as_local(dt_util.utcnow()), cycle)
    return point.phase


def _reason(entry_data: dict[str, Any], *, force: bool) -> str:
    if entry_data.get(ATTR_BEDTIME, False):
        return "bedtime"
    if force:
        return "forced_update"
    return "periodic_update"


def _supported_modes_from_state(state) -> set[str]:
    """Return supported_color_modes as a lowercase set from a state object."""
    if state is None:
        return set()
    modes = state.attributes.get("supported_color_modes")
    if not modes:
        return set()
    return {str(m).lower() for m in modes}


def _log_action(
    hass: HomeAssistant,
    *,
    entry_id: str,
    light_id: str,
    action: str,
    reason: str,
    brightness_pct: int | None = None,
    kelvin: int | None = None,
    transition: float | None = None,
    log_to_logbook: bool = False,
) -> None:
    """Add contextual traceability in Logbook + debug logs."""
    if log_to_logbook:
        parts: list[str] = [f"{reason}: {action}"]
        logbook.async_log_entry(
            hass,
            name="Periodic Lights",
            message=", ".join(parts),
            domain=DOMAIN,
            entity_id=light_id,
        )

    _LOGGER.debug(
        "PL ACTION | entry_id=%s light=%s action=%s reason=%s bri=%s kelvin=%s transition=%s",
        entry_id,
        light_id,
        action,
        reason,
        brightness_pct,
        kelvin,
        transition,
    )


def _as_number(value: Any) -> float | None:
    """Return a numeric state attribute, or None if it is missing or malformed."""
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _record_expected_change(
    entry_data: dict[str, Any],
    *,
    hass: HomeAssistant,
    light_ids: list[str],
    brightness_pct: int | None,
    kelvin: int | None,
    transition: float,
) -> None:
    """Record what we *expect* the device state to become soon."""
    now_ts = dt_util.utcnow().timestamp()
    window = max(2.0, float(transition) + 2.0) if transition > 0 else 2.0
    until = now_ts + window

    expected_map: dict[str, Any] = entry_data.get(ATTR_EXPECTED_CHANGES)
    if expected_map is None or not isinstance(expected_map, dict):
        expected_map = {}
        entry_data[ATTR_EXPECTED_CHANGES] = expected_map

    for lid in light_ids:
        state = hass.states.get(lid)
        attrs = state.attributes if state is not None else {}
        brightness = _as_number(attrs.get("layered_lights_control_brightness", attrs.get("brightness")))
        kelvin_now = _as_number(attrs.get("layered_lights_control_kelvin", attrs.get("color_temp_kelvin")))
        previous = expected_map.get(lid, {})
        if previous.get("until", 0) < now_ts:
            previous = {}
        # The first command after a light turns on settles the turn-on. A split
        # update's second step continues the same settling period.
        pending = entry_data.get(ATTR_TURN_ON_PENDING)
        settling = bool(previous.get("settling")) or bool(pending and lid in pending)
        if pending:
            pending.discard(lid)
        elif lid in entry_data.get(ATTR_TURN_ON_PENDING_UNTIL, {}):
            # Turned on with "transition when light turns on" off; our command ends the
            # wait for the rest of the turn-on's reports.
            entry_data[ATTR_TURN_ON_PENDING_UNTIL].pop(lid)
        expected_map[lid] = {
            "start_brightness_pct": round(brightness / 255 * 100) if brightness is not None else None,
            "start_kelvin": round(kelvin_now) if kelvin_now is not None else None,
            "until": until,
            "brightness_pct": brightness_pct if brightness_pct is not None else previous.get("brightness_pct"),
            "color_temp_kelvin": kelvin if kelvin is not None else previous.get("color_temp_kelvin"),
            "expects_color_change": False,
            # True until the service call for this command returns.
            "in_flight": True,
            # True for the command that adapts a light as it turns on. Until
            # "until", reports without a user context are not judged: they
            # describe the turn-on itself, which this command replaces.
            "settling": settling,
        }


def layered_group_owner(hass: HomeAssistant, data: dict[str, Any], light_id: str) -> str | None:
    """A selected virtual group owns its members, including across PL entries."""
    entries = [data, *all_entry_data(hass)]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for group_id in entry.get(CONF_LIGHTS, []):
            if group_id == light_id:
                continue
            group = hass.states.get(group_id)
            members = group.attributes.get("layered_lights_members", []) if group else []
            if isinstance(members, (list, tuple)) and light_id in members:
                return group_id
    return None


def light_adaptation_status(hass: HomeAssistant, data: dict[str, Any], light_id: str) -> str:
    """Return the same eligibility reason used by control and diagnostics."""
    state = hass.states.get(light_id)
    if layered_group_owner(hass, data, light_id):
        return "controlled_by_group"
    if state is not None and state.attributes.get("layered_lights_preview_active"):
        return "group_preview"
    if state is None or state.state in ("unknown", "unavailable"):
        return "light_unavailable"
    if state.state != "on":
        return "light_off"
    if not data.get(ATTR_ENABLED, True):
        return "integration_disabled"
    if not (data.get(ATTR_BRIGHTNESS_ENABLED, True) or data.get(ATTR_COLOR_TEMP_ENABLED, True)):
        return "controls_disabled"
    if light_id in data.get(ATTR_OVERRIDDEN_LIGHTS, set()):
        return "manually_overridden"
    return "adapting"


def light_targets(
    data: dict[str, Any], light_id: str, shaped: float, temperature_shaped: float,
    kelvin_range: tuple[int, int] | None = None,
) -> tuple[int | None, int | None]:
    """Calculate command targets, including bedtime, per-light ranges, and the bulb's limits.

    kelvin_range is what the light supports. A light asked for more stops at its limit
    and reports that, which would not match the target.
    """
    settings = data.get(ATTR_LIGHT_SETTINGS, {}).get(light_id, {})
    def value(key, default):
        return float(settings.get(key, data.get(key, default)))
    pct = 0.0 if data.get(ATTR_BEDTIME, False) else shaped
    temperature_pct = 0.0 if data.get(ATTR_BEDTIME, False) else temperature_shaped
    brightness = None
    kelvin = None
    if data.get(ATTR_BRIGHTNESS_ENABLED, True):
        brightness = round(max(0, min(100, map_pct_to_range(
            pct, value(CONF_MIN_BRIGHTNESS, DEFAULT_MIN_BRIGHTNESS), value(CONF_MAX_BRIGHTNESS, DEFAULT_MAX_BRIGHTNESS)
        ))))
        # A light that is off is not adapted, so a preview that turned one off could
        # not turn it back on.
        if data.get(ATTR_LIVE_PREVIEW_SETTINGS) is not None:
            brightness = max(1, brightness)
    if data.get(ATTR_COLOR_TEMP_ENABLED, True):
        target = map_pct_to_range(temperature_pct, value(CONF_MIN_KELVIN, DEFAULT_MIN_KELVIN), value(CONF_MAX_KELVIN, DEFAULT_MAX_KELVIN))
        if target > 0:
            kelvin = round(target)
            if kelvin_range is not None:
                kelvin = max(kelvin_range[0], min(kelvin_range[1], kelvin))
    return brightness, kelvin


def cancel_pending_light_updates(entry_data: dict[str, Any]) -> None:
    """Cancel entry-owned updates, including a delayed split color step."""
    for task in tuple(entry_data.get(ATTR_UPDATE_TASKS, ())):
        task.cancel()


async def async_update_lights_for_entry(
    hass: HomeAssistant, entry_id: str, *, force: bool = False, only: Collection[str] | None = None,
) -> None:
    """Update the lights in a task of its own, which disabling or unloading can cancel.

    With only, the setup's other lights and any update they are part of are left alone.

    The caller may be someone's script, waiting for a button press to finish. It must
    not be cancelled along with the update, so it only waits for the task.
    """
    entry_data = get_entry_data(hass, entry_id)
    if entry_data is None:
        return
    if entry_data.get(ATTR_APPLYING_SETTINGS):
        # Applying several settings ends with one forced update.
        return
    if entry_data.get(ATTR_RESTORING):
        if force:
            entry_data[ATTR_UPDATE_HELD] = True
        return
    lights = set(entry_data.get(CONF_LIGHTS) or ())
    if only is not None:
        lights &= set(only)
    tasks: dict[asyncio.Task, set[str]] = entry_data.setdefault(ATTR_UPDATE_TASKS, {})
    # A long split transition must finish before a periodic update reaches its lights.
    if tasks and not force:
        lights -= set().union(*tasks.values())
        if not lights:
            return
    task = asyncio.create_task(
        _async_run_update(hass, entry_id, lights, force=force), name=f"{DOMAIN} update {entry_id}"
    )
    tasks[task] = lights
    task.add_done_callback(lambda done: tasks.pop(done, None))
    await asyncio.wait({task})


async def _async_run_update(hass: HomeAssistant, entry_id: str, lights: set[str], *, force: bool) -> None:
    try:
        await _async_update_lights_for_entry(hass, entry_id, lights, force=force)
    except Exception:
        # Nothing reads this task's result; log with context. CancelledError is not
        # an Exception, so unload and shutdown still cancel the update.
        _LOGGER.exception("Periodic Lights update failed | entry_id=%s force=%s", entry_id, force)


async def _async_update_lights_for_entry(
    hass: HomeAssistant,
    entry_id: str,
    only: set[str],
    *,
    force: bool = False,
) -> None:
    """Apply current settings to these lights of the entry."""
    entry_data: dict[str, Any] | None = get_entry_data(hass, entry_id)
    if not entry_data:
        if force:
            async_dispatcher_send(hass, f"{SIGNAL_UPDATE_SENSORS}_{entry_id}")
        return

    if force:
        async_dispatcher_send(hass, f"{SIGNAL_UPDATE_SENSORS}_{entry_id}")

    if not entry_data.get(ATTR_ENABLED, True):
        return

    lights = [light_id for light_id in entry_data.get(CONF_LIGHTS) or [] if light_id in only]
    if not lights:
        return

    now = dt_util.utcnow()
    # A forced update sends its lights their current targets, so for them it replaces any
    # update still under way. Without this, a split update waiting out its brightness
    # step would send its older color temperature after the newer one.
    generations: dict[str, int] = entry_data.setdefault(ATTR_UPDATE_GENERATION, {})
    if force:
        for light_id in lights:
            generations[light_id] = generations.get(light_id, 0) + 1
    started = {light_id: generations.get(light_id, 0) for light_id in lights}

    transition = float(entry_data.get(CONF_TRANSITION, DEFAULT_TRANSITION))
    if entry_data.get(ATTR_LIVE_PREVIEW_SETTINGS) is not None:
        # Short transitions keep the lights close to the panel during a preview.
        transition = min(transition, LIVE_PREVIEW_MAX_TRANSITION)

    # Boost swaps the shape and a live preview swaps the settings; eligibility,
    # overrides, and transitions still come from the setup.
    curve_settings = effective_settings(entry_data)
    shaping_param = float(curve_settings.get(ATTR_SHAPING_PARAM, DEFAULT_SHAPING_PARAM))
    shaping_func = curve_settings.get(ATTR_SHAPING_FUNCTION, DEFAULT_SHAPING_FUNCTION)

    phase = _compute_phase_with_optional_override(hass, curve_settings)
    pct_shaped = apply_shaping(phase, shaping_func, shaping_param)
    temperature_settings = temperature_curve_settings(curve_settings)
    temperature_phase = _compute_phase_with_optional_override(hass, temperature_settings)
    temperature_shaped = apply_shaping(
        temperature_phase,
        temperature_settings.get(ATTR_SHAPING_FUNCTION, DEFAULT_SHAPING_FUNCTION),
        temperature_settings.get(ATTR_SHAPING_PARAM, DEFAULT_SHAPING_PARAM),
    )

    reason = _reason(entry_data, force=force)

    # Collect all light data first
    lights_to_turn_off: list[tuple[str, float]] = []  # (light_id, transition)
    lights_to_update: list[tuple[str, int | None, int | None]] = []  # (light_id, bri, kelvin)

    for light_id in lights:
        if light_adaptation_status(hass, entry_data, light_id) != "adapting":
            continue
        desired_bri, desired_kelvin = light_targets(
            curve_settings, light_id, pct_shaped, temperature_shaped,
            supported_kelvin_range(hass.states.get(light_id)),
        )

        if desired_bri is not None and desired_bri < 1:
            lights_to_turn_off.append((light_id, transition))
            continue
        if not force:
            last = entry_data.get(ATTR_LAST_APPLIED, {}).get(light_id, {})
            if desired_bri == last.get("brightness_pct"):
                desired_bri = None
            if desired_kelvin == last.get("color_temp_kelvin"):
                desired_kelvin = None
        if desired_bri is None and desired_kelvin is None:
            continue
        lights_to_update.append((light_id, desired_bri, desired_kelvin))

    async def _call_light(service: str, entity_ids: list[str], data: dict[str, Any]) -> None:
        # State may change while a split update waits for its first transition.
        current = get_entry_data(hass, entry_id)
        if current is not entry_data or not current.get(ATTR_ENABLED, True):
            return
        if "color_temp_kelvin" in data and not current.get(ATTR_COLOR_TEMP_ENABLED, True):
            data = {key: value for key, value in data.items() if key != "color_temp_kelvin"}
        if "brightness_pct" in data and not current.get(ATTR_BRIGHTNESS_ENABLED, True):
            data = {key: value for key, value in data.items() if key != "brightness_pct"}
        if service == "turn_on" and not (data.keys() & {"brightness_pct", "color_temp_kelvin"}):
            return
        eligible = [
            lid for lid in entity_ids
            if lid in current.get(CONF_LIGHTS, [])
            and generations.get(lid, 0) == started[lid]
            and light_adaptation_status(hass, current, lid) == "adapting"
        ]
        if not eligible:
            return
        svc_data = {"entity_id": eligible, **data}
        context = Context()
        if (levels := entry_data.get(ATTR_CHOSEN_LEVELS)) is not None:
            levels.ignore(context)
        _record_expected_change(
            entry_data, hass=hass, light_ids=eligible,
            brightness_pct=data.get("brightness_pct"), kelvin=data.get("color_temp_kelvin"),
            transition=float(data.get("transition", 0)),
        )
        expected = {lid: entry_data[ATTR_EXPECTED_CHANGES][lid] for lid in eligible}
        try:
            # Cache only successful service executions, so failures can be retried.
            # A light that never answers must not hold up the setup's later updates.
            async with asyncio.timeout(float(data.get("transition", 0)) + COMMAND_TIMEOUT):
                await hass.services.async_call("light", service, svc_data, blocking=True, context=context)
        except BaseException as err:
            for lid in eligible:
                if entry_data.get(ATTR_EXPECTED_CHANGES, {}).get(lid) is expected[lid]:
                    entry_data[ATTR_EXPECTED_CHANGES].pop(lid, None)
                    if expected[lid].get("settling"):
                        # The retry is still this light's turn-on command.
                        entry_data.setdefault(ATTR_TURN_ON_PENDING, set()).add(lid)
                entry_data.get(ATTR_LAST_APPLIED, {}).pop(lid, None)
            if not isinstance(err, (HomeAssistantError, vol.Invalid, TimeoutError)):
                raise
            # An unreachable light must not stop the other groups in this pass.
            # Warn once; stay at debug while the same lights keep failing.
            failed = entry_data.setdefault(ATTR_FAILED_LIGHTS, set())
            log = _LOGGER.debug if failed.issuperset(eligible) else _LOGGER.warning
            failed.update(eligible)
            log(
                "Periodic Lights command failed, will retry on the next update | "
                "entry_id=%s service=light.%s entity_ids=%s error=%s",
                entry_id, service, eligible, str(err) or "no answer in time",
            )
            return
        finally:
            for record in expected.values():
                record["in_flight"] = False
        entry_data.get(ATTR_FAILED_LIGHTS, set()).difference_update(eligible)
        for lid in eligible:
            # Off/on, disable, or override clearing during the call invalidates this session.
            if (service == "turn_on"
                and get_entry_data(hass, entry_id) is entry_data
                and entry_data.get(ATTR_EXPECTED_CHANGES, {}).get(lid) is expected[lid]
                and light_adaptation_status(hass, entry_data, lid) == "adapting"):
                last = entry_data.setdefault(ATTR_LAST_APPLIED, {}).setdefault(lid, {})
                last.update({key: data[key] for key in ("brightness_pct", "color_temp_kelvin") if key in data})
        sent = dt_util.utcnow().isoformat()
        for lid in eligible:
            entry_data.setdefault(ATTR_LAST_COMMAND_SENT, {})[lid] = sent
        async_dispatcher_send(hass, f"{SIGNAL_REFRESH_ENTITIES}_{entry_id}")

    # Handle turn_off commands
    turn_off_by_transition: dict[float, list[str]] = {}
    for light_id, trans in lights_to_turn_off:
        turn_off_by_transition.setdefault(trans, []).append(light_id)

    for trans, entity_ids in turn_off_by_transition.items():
        data: dict[str, Any] = {}
        if trans > 0:
            data["transition"] = trans

        for lid in entity_ids:
            _log_action(
                hass,
                entry_id=entry_id,
                light_id=lid,
                action="turn_off",
                reason=reason,
                transition=trans if trans > 0 else None,
                log_to_logbook=True,
            )

        await _call_light("turn_off", entity_ids, data)


    # Handle turn_on commands
    split_mode = bool(entry_data.get(ATTR_SPLIT_SERVICE_CALLS, False))

    split_lights: list[tuple[str, int | None, int | None]] = []
    regular_lights: list[tuple[str, int | None, int | None]] = []

    for light_id, bri, kelvin in lights_to_update:
        if split_mode and transition > 0 and bri is not None and kelvin is not None:
            split_lights.append((light_id, bri, kelvin))
        else:
            regular_lights.append((light_id, bri, kelvin))

    # Batch regular lights by (brightness, kelvin, transition)
    regular_groups: dict[tuple[int | None, int | None, float], list[str]] = {}
    for light_id, bri, kelvin in regular_lights:
        key = (bri, kelvin, transition)
        regular_groups.setdefault(key, []).append(light_id)

    for (bri, kelvin, trans), entity_ids in regular_groups.items():
        data: dict[str, Any] = {}
        if bri is not None:
            data["brightness_pct"] = int(bri)
        if kelvin is not None:
            data["color_temp_kelvin"] = int(kelvin)
        if trans > 0:
            data["transition"] = trans
        if not data:
            continue

        for lid in entity_ids:
            _log_action(
                hass,
                entry_id=entry_id,
                light_id=lid,
                action="turn_on",
                reason=reason,
                brightness_pct=bri,
                kelvin=kelvin,
                transition=trans if trans > 0 else None,
            )

        await _call_light("turn_on", entity_ids, data)

    # Split-mode lights (two-step process: brightness then color temp)
    if split_lights:
        # --- Step 1: brightness with transition ---
        bri_groups: dict[int, list[str]] = {}
        for light_id, bri, _kelvin in split_lights:
            if bri is not None:
                bri_groups.setdefault(bri, []).append(light_id)

        brightness_tasks = []
        for bri, entity_ids in bri_groups.items():
            data = {"brightness_pct": int(bri), "transition": transition}

            for lid in entity_ids:
                _log_action(
                    hass,
                    entry_id=entry_id,
                    light_id=lid,
                    action="turn_on (brightness step)",
                    reason=reason,
                    brightness_pct=bri,
                    transition=transition,
                )

            brightness_tasks.append(_call_light("turn_on", entity_ids, data))

        if brightness_tasks:
            await asyncio.gather(*brightness_tasks)

        if transition > 0:
            await asyncio.sleep(transition)

        # --- Step 2: color temp with transition ---
        kelvin_groups: dict[int, list[str]] = {}
        for light_id, _bri, kelvin in split_lights:
            if kelvin is not None:
                kelvin_groups.setdefault(kelvin, []).append(light_id)

        color_temp_tasks = []
        for kelvin, entity_ids in kelvin_groups.items():
            data = {"color_temp_kelvin": int(kelvin), "transition": transition}

            for lid in entity_ids:
                _log_action(
                    hass,
                    entry_id=entry_id,
                    light_id=lid,
                    action="turn_on (color_temp step)",
                    reason=reason,
                    kelvin=kelvin,
                    transition=transition,
                )

            color_temp_tasks.append(_call_light("turn_on", entity_ids, data))

        if color_temp_tasks:
            await asyncio.gather(*color_temp_tasks)
    entry_data[ATTR_LAST_LIGHT_UPDATE] = now

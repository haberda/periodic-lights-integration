# __init__.py
from __future__ import annotations

import logging
from pprint import pformat
from typing import Any

from homeassistant.components import logbook
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    PLATFORMS,
    CONF_LIGHTS,
    CONF_MIN_BRIGHTNESS,
    CONF_MAX_BRIGHTNESS,
    CONF_MIN_KELVIN,
    CONF_MAX_KELVIN,
    CONF_AREA_IDS,
    CONF_USE_HIDDEN,
    CONF_UPDATE_INTERVAL,
    CONF_TRANSITION,
    CONF_DEBOUNCE_DELAY,
    ATTR_ENABLED,
    ATTR_BRIGHTNESS_ENABLED,
    ATTR_COLOR_TEMP_ENABLED,
    ATTR_SPLIT_SERVICE_CALLS,
    ATTR_BEDTIME,
    ATTR_LIGHT_SETTINGS,
    ATTR_TRANSITION_ON_TURN_ON,
    ATTR_USE_FIXED_MIN_TIME,
    ATTR_FIXED_MIN_TIME,
    ATTR_SHAPING_PARAM,
    ATTR_SHAPING_FUNCTION,
    DEFAULT_MIN_KELVIN,
    DEFAULT_MAX_KELVIN,
    DEFAULT_UPDATE_INTERVAL,
    DEFAULT_TRANSITION,
    DEFAULT_DEBOUNCE_DELAY,
    TURN_ON_REPORT_GRACE,
    DEFAULT_SHAPING_PARAM,
    DEFAULT_SHAPING_FUNCTION,
    SIGNAL_REFRESH_ENTITIES,
    ATTR_LIGHT_ON_LISTENER,
    ATTR_OVERRIDDEN_LIGHTS,
    ATTR_RESTORING,
    ATTR_UPDATE_HELD,
    ATTR_TURN_ON_PENDING,
    ATTR_CHOSEN_LEVELS,
    ATTR_TURN_ON_CONTEXT,
    ATTR_TURN_ON_PENDING_UNTIL,
    ATTR_OVERRIDE_VALUES,
    ATTR_EXPECTED_CHANGES,
    ATTR_LAST_APPLIED,
    ATTR_CONTROLLED_LIGHTS,
    ATTR_OVERRIDE_DETECTION_READY,
    ATTR_RESCHEDULE_LIGHT_UPDATES,
    ATTR_STOP_LIGHT_UPDATES,
    ATTR_BOOST_ACTIVE,
    ATTR_BOOST_UNTIL,
    ATTR_BOOST_SHAPING_FUNCTION,
    ATTR_BOOST_SHAPING_PARAM,
    ATTR_BOOST_DURATION,
    DEFAULT_BOOST_SHAPING_FUNCTION,
    DEFAULT_BOOST_SHAPING_PARAM,
    DEFAULT_BOOST_DURATION,
)
from .runtime import get_entry_data
from .boost_control import cancel_boost_timer
from .light_selection import (
    SelectionRules,
    async_resolve_entry_lights,
    get_effective,
)
from .entity import async_remove_other_lights_entities
from .light_control import async_update_lights_for_entry, cancel_pending_light_updates, layered_group_owner
from .light_state import (
    BRIGHTNESS_TOLERANCE,
    KELVIN_TOLERANCE,
    NO_STATE,
    color_changed,
    color_is_expected,
    has_values,
    in_color_mode,
    light_values,
)
from .light_state import brightness_pct as _get_brightness_pct_from_state
from .light_state import color_temp_kelvin as _get_kelvin_from_state
from .live_preview import end_live_preview_on_unload
from .panel import async_register_panel
from .turn_on_level import ChosenLevels
from .update_schedule import next_update_time, update_offset
from .websocket import async_register_websocket_commands

_LOGGER = logging.getLogger(__name__)

# Seconds to wait after a registry change before re-resolving area lights
REGISTRY_REFRESH_DELAY = 2

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Register what all setups share; each setup is a config entry."""
    async_register_websocket_commands(hass)
    await async_register_panel(hass)
    return True


def _now_ts(hass: HomeAssistant) -> float:
    """Timestamp in seconds (UTC epoch is fine here)."""
    return dt_util.utcnow().timestamp()


def _matches_expected(
    *, expected: dict[str, Any], old_state, new_state,
    brightness_enabled: bool, color_temp_enabled: bool,
) -> bool:
    """Recognize target values and intermediate device transition reports.

    Explicit user commands always take priority. Devices without service context
    are matched only while moving toward the active target, within its bounds.
    """
    context = getattr(new_state, "context", None)
    if getattr(context, "user_id", None) is not None:
        return False

    # A report that lands while our own command is still executing describes the
    # light before that command took effect, for example the tail of the action
    # that turned the light on. The command supersedes it, so it is not judged.
    # The same holds for the whole window of the command that adapts a light as
    # it turns on: lights that hold back reports during a transition can report
    # the turn-on's own level when the transition ends.
    if expected.get("in_flight", False) or expected.get("settling", False):
        return True

    checks = (
        (brightness_enabled, "brightness_pct", "start_brightness_pct", _get_brightness_pct_from_state, BRIGHTNESS_TOLERANCE),
        (color_temp_enabled, "color_temp_kelvin", "start_kelvin", _get_kelvin_from_state, KELVIN_TOLERANCE),
    )
    for enabled, key, start_key, read, tolerance in checks:
        if not enabled or read(old_state) == read(new_state):
            continue
        target = expected.get(key)
        value = read(new_state)
        start = expected.get(start_key)
        previous = read(old_state)
        if target is None or value is None:
            return False
        if abs(value - target) <= tolerance:
            continue
        if start is None or previous is None:
            return False
        if not min(start, target) - tolerance <= value <= max(start, target) + tolerance:
            return False
        if abs(value - target) > abs(previous - target) + tolerance:
            return False
    return True


def _is_device_report(
    *, target: dict[str, Any], old_state, new_state,
    brightness_enabled: bool, color_temp_enabled: bool,
) -> bool:
    """Recognize a report, without a user context, that only describes the light.

    Each changed channel must either appear or disappear (a value to or from None, other
    than by changing to or from a color), or settle at the last target sent.

    A ZHA group has no brightness or color temperature until its members report, and
    can lose them while members drop out. A value appearing from None is the light
    reporting its state, not a change away from anything we know.

    A light in a color mode has no color temperature either, but it has reported: the
    color mode is set, where a group that has not reported has none. Changing to a color
    is therefore a real change, and changing from a color to white is judged against the
    target like any other value. A light that stays in a color mode, as one without a
    color temperature mode always does, is judged by its color.

    Settling at the target has no time limit. Some lights, ZHA groups among them, hold
    reports back during a transition and refresh afterwards, so the light arriving at
    the target can be reported after the expected-change window. A report at the value
    we last sent leaves the light where the next update would put it anyway, so there is
    nothing to respect, however late it comes.

    A report with a user context is still an override, even at the target: a person
    chose that value, and the override rule for people does not depend on it.
    """
    context = getattr(new_state, "context", None)
    if getattr(context, "user_id", None) is not None:
        return False
    checks = (
        (brightness_enabled, "brightness_pct", _get_brightness_pct_from_state, BRIGHTNESS_TOLERANCE),
        (color_temp_enabled, "color_temp_kelvin", _get_kelvin_from_state, KELVIN_TOLERANCE),
    )
    changed = False
    for enabled, key, read, tolerance in checks:
        previous, value = read(old_state), read(new_state)
        if not enabled or previous == value:
            continue
        changed = True
        is_color_temp = key == "color_temp_kelvin"
        if value is None:
            if is_color_temp and in_color_mode(new_state):
                return False
            continue
        if previous is None and not (is_color_temp and in_color_mode(old_state)):
            continue
        wanted = target.get(key)
        if wanted is None or abs(value - wanted) > tolerance:
            return False
    if color_temp_enabled and color_changed(old_state, new_state):
        changed = True
        if not color_is_expected(old_state, new_state, target.get("color_temp_kelvin")):
            return False
    return changed


def _light_name(hass: HomeAssistant, entity_id: str) -> str:
    st = hass.states.get(entity_id)
    if st is None:
        return entity_id
    return st.name or entity_id


def _logbook_under_control(hass: HomeAssistant, *, setup_name: str, light_id: str) -> None:
    logbook.async_log_entry(
        hass,
        name="Periodic Lights",
        message=f"{setup_name}: Periodic Lights now controlling {_light_name(hass, light_id)}",
        domain=DOMAIN,
        entity_id=light_id,
    )


def _logbook_overridden(hass: HomeAssistant, *, setup_name: str, light_id: str) -> None:
    logbook.async_log_entry(
        hass,
        name="Periodic Lights",
        message=f"{setup_name}: Periodic Lights manual override detected for {_light_name(hass, light_id)}",
        domain=DOMAIN,
        entity_id=light_id,
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Periodic Lights from a config entry."""
    _LOGGER.debug(
        "Periodic Lights SETUP ENTRY | entry_id=%s\nDATA: %s\nOPTIONS: %s",
        entry.entry_id,
        pformat(dict(entry.data)),
        pformat(dict(entry.options)),
    )

    setup_name = entry.title

    def _notify_entry_state_changed() -> None:
        # Switches, sensors, and the preview listen for this signal.
        async_dispatcher_send(hass, f"{SIGNAL_REFRESH_ENTITIES}_{entry.entry_id}")

    selection_rules = SelectionRules.from_entry(entry)
    effective_lights = await async_resolve_entry_lights(hass, entry)

    entry_state: dict[str, Any] = {
        CONF_AREA_IDS: list(selection_rules.area_ids),
        CONF_USE_HIDDEN: selection_rules.include_hidden,
        CONF_LIGHTS: effective_lights,
        CONF_MIN_BRIGHTNESS: get_effective(entry, CONF_MIN_BRIGHTNESS, 0),
        CONF_MAX_BRIGHTNESS: get_effective(entry, CONF_MAX_BRIGHTNESS, 100),
        CONF_MIN_KELVIN: get_effective(entry, CONF_MIN_KELVIN, DEFAULT_MIN_KELVIN),
        CONF_MAX_KELVIN: get_effective(entry, CONF_MAX_KELVIN, DEFAULT_MAX_KELVIN),
        CONF_UPDATE_INTERVAL: get_effective(entry, CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL),
        CONF_TRANSITION: get_effective(entry, CONF_TRANSITION, DEFAULT_TRANSITION),
        CONF_DEBOUNCE_DELAY: get_effective(entry, CONF_DEBOUNCE_DELAY, DEFAULT_DEBOUNCE_DELAY),
        ATTR_ENABLED: True,
        ATTR_BRIGHTNESS_ENABLED: True,
        ATTR_COLOR_TEMP_ENABLED: True,
        ATTR_SPLIT_SERVICE_CALLS: False,
        ATTR_BEDTIME: False,
        ATTR_LIGHT_SETTINGS: {},
        ATTR_TRANSITION_ON_TURN_ON: True,
        ATTR_USE_FIXED_MIN_TIME: False,
        ATTR_FIXED_MIN_TIME: 0.0,
        ATTR_SHAPING_PARAM: DEFAULT_SHAPING_PARAM,
        ATTR_SHAPING_FUNCTION: DEFAULT_SHAPING_FUNCTION,
        ATTR_BOOST_ACTIVE: False,
        ATTR_BOOST_UNTIL: None,
        ATTR_BOOST_SHAPING_FUNCTION: DEFAULT_BOOST_SHAPING_FUNCTION,
        ATTR_BOOST_SHAPING_PARAM: DEFAULT_BOOST_SHAPING_PARAM,
        ATTR_BOOST_DURATION: DEFAULT_BOOST_DURATION,
        ATTR_OVERRIDDEN_LIGHTS: set(),
        ATTR_EXPECTED_CHANGES: {},
        ATTR_LAST_APPLIED: {},
        ATTR_CONTROLLED_LIGHTS: set(),
        ATTR_OVERRIDE_DETECTION_READY: False,
        ATTR_LIGHT_ON_LISTENER: None,
    }

    entry.runtime_data = entry_state

    # ---- Enable override detection after HA startup + grace ----
    @callback
    def _enable_override_detection(_now=None) -> None:
        st = get_entry_data(hass, entry.entry_id)
        if not st:
            return
        st[ATTR_OVERRIDE_DETECTION_READY] = True
        _LOGGER.debug("PL OVERRIDE DETECTION READY | entry_id=%s", entry.entry_id)

    @callback
    def _on_started_for_override(_hass: HomeAssistant) -> None:
        entry.async_on_unload(async_call_later(hass, 15, _enable_override_detection))

    # async_at_started runs the callback now if Home Assistant has started, and
    # its unsubscribe is safe to call after the one-time listener has fired.
    entry.async_on_unload(async_at_started(hass, _on_started_for_override))

    # ---- Reload entry when options change ----
    async def _update_listener(_hass: HomeAssistant, updated_entry: ConfigEntry) -> None:
        await _hass.config_entries.async_reload(updated_entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_update_listener))

    # ---- Listener for configured lights state changes ----
    unsub = entry_state.get(ATTR_LIGHT_ON_LISTENER)
    if unsub is not None:
        unsub()
        entry_state[ATTR_LIGHT_ON_LISTENER] = None

    @callback
    def _forget_commands_for_light(state: dict[str, Any], light_id: str) -> None:
        """Drop what we know about commands sent while the light was last on."""
        expected = state.get(ATTR_EXPECTED_CHANGES, {})
        expected.pop(light_id, None)

        last = state.get(ATTR_LAST_APPLIED, {})
        last.pop(light_id, None)

        state.get(ATTR_TURN_ON_PENDING, set()).discard(light_id)
        state.get(ATTR_TURN_ON_PENDING_UNTIL, {}).pop(light_id, None)
        state.get(ATTR_TURN_ON_CONTEXT, {}).pop(light_id, None)

    @callback
    def _clear_override_for_light(state: dict[str, Any], light_id: str) -> None:
        overrides: set[str] = state.get(ATTR_OVERRIDDEN_LIGHTS, set())
        before = light_id in overrides
        overrides.discard(light_id)
        state.get(ATTR_OVERRIDE_VALUES, {}).pop(light_id, None)
        _forget_commands_for_light(state, light_id)

        if before:
            _notify_entry_state_changed()

    @callback
    def _mark_control_for_light_once(state: dict[str, Any], light_id: str) -> None:
        # A disabled setup controls nothing. Enabling it logs the lights that are on.
        if not state.get(ATTR_ENABLED, True):
            _notify_entry_state_changed()
            return
        controlled: set[str] = state.get(ATTR_CONTROLLED_LIGHTS)
        if controlled is None or not isinstance(controlled, set):
            controlled = set()
            state[ATTR_CONTROLLED_LIGHTS] = controlled

        # If it was overridden, taking control clears override
        overrides: set[str] = state.get(ATTR_OVERRIDDEN_LIGHTS, set())
        was_overridden = light_id in overrides
        overrides.discard(light_id)

        # Only emit logbook once per on-session, but allow logging when it was overridden
        if light_id in controlled and not was_overridden:
            _notify_entry_state_changed()
            return

        controlled.add(light_id)
        _logbook_under_control(hass, setup_name=setup_name, light_id=light_id)
        _notify_entry_state_changed()

    @callback
    def _mark_overridden(state: dict[str, Any], light_id: str) -> None:
        overrides: set[str] = state.get(ATTR_OVERRIDDEN_LIGHTS, set())
        already_overridden = light_id in overrides
        overrides.add(light_id)
        state[ATTR_OVERRIDDEN_LIGHTS] = overrides

        # Remove from "controlled once" set so we can log takeover again later
        controlled: set[str] = state.get(ATTR_CONTROLLED_LIGHTS, set())
        controlled.discard(light_id)

        if not already_overridden:
            _logbook_overridden(hass, setup_name=setup_name, light_id=light_id)

        _notify_entry_state_changed()

    # ---- Coalesce turn-on updates ----
    # A scene can switch on many lights at once. Each turn-on would otherwise
    # start its own forced update. The setup's other lights are already adapted.
    cancel_turn_on_update = None
    turned_on: set[str] = set()

    @callback
    def _run_turn_on_update(_now=None) -> None:
        nonlocal cancel_turn_on_update
        cancel_turn_on_update = None
        lights = frozenset(turned_on)
        turned_on.clear()
        hass.async_create_task(
            async_update_lights_for_entry(hass, entry.entry_id, force=True, only=lights)
        )

    def _turn_on_delay(state: dict[str, Any]) -> float:
        try:
            return max(0.0, float(state.get(CONF_DEBOUNCE_DELAY, DEFAULT_DEBOUNCE_DELAY)))
        except (TypeError, ValueError):
            return float(DEFAULT_DEBOUNCE_DELAY)

    @callback
    def _schedule_turn_on_update(state: dict[str, Any]) -> None:
        nonlocal cancel_turn_on_update
        delay = _turn_on_delay(state)
        if cancel_turn_on_update is not None:
            cancel_turn_on_update()
            cancel_turn_on_update = None
        if delay == 0:
            _run_turn_on_update()
            return
        # Each turn-on restarts the wait, so a burst ends in one update.
        cancel_turn_on_update = async_call_later(hass, delay, _run_turn_on_update)

    @callback
    def _cancel_turn_on_update() -> None:
        nonlocal cancel_turn_on_update
        if cancel_turn_on_update is not None:
            cancel_turn_on_update()
            cancel_turn_on_update = None

    entry.async_on_unload(_cancel_turn_on_update)

    @callback
    def _level_was_chosen(state: dict[str, Any], light_id: str, new_state) -> bool:
        """Whether the action behind this state asked for a level the setup would change."""
        return bool(state.get(ATTR_ENABLED, True)) and state[ATTR_CHOSEN_LEVELS].chosen_for(
            getattr(new_state, "context", None), light_id,
            brightness=bool(state.get(ATTR_BRIGHTNESS_ENABLED, True)),
            color=bool(state.get(ATTR_COLOR_TEMP_ENABLED, True)),
        )

    @callback
    def _handle_light_state_change(event) -> None:
        """Handle on/off events and continuously detect manual adjustments."""
        entity_id: str | None = event.data.get("entity_id")
        if not entity_id:
            return

        state = (get_entry_data(hass, entry.entry_id) or {})
        lights: list[str] = state.get(CONF_LIGHTS, []) or []
        if entity_id not in lights:
            return

        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        if new_state is None:
            return

        if layered_group_owner(hass, state, entity_id):
            return
        if new_state.attributes.get("layered_lights_preview_active"):
            state.get(ATTR_LAST_APPLIED, {}).pop(entity_id, None)
            return
        if old_state is not None and old_state.attributes.get("layered_lights_preview_active"):
            # Restoration has settled: resume without mistaking the restored
            # state for a manual override or deduplicating away the next update.
            state.get(ATTR_EXPECTED_CHANGES, {}).pop(entity_id, None)
            state.get(ATTR_LAST_APPLIED, {}).pop(entity_id, None)
            hass.async_create_task(async_update_lights_for_entry(hass, entry.entry_id, force=True))
            return

        old_on = old_state is not None and old_state.state == "on"
        new_on = new_state.state == "on"
        overridden = entity_id in state.get(ATTR_OVERRIDDEN_LIGHTS, set())

        # A light that drops off the network was not turned off. Keep its override and
        # the values it had, to recognize it when it comes back.
        if overridden and new_state.state in NO_STATE:
            if old_on:
                state.setdefault(ATTR_OVERRIDE_VALUES, {})[entity_id] = light_values(old_state)
            _forget_commands_for_light(state, entity_id)
            _notify_entry_state_changed()
            return
        # Back as it was left: still overridden. A light that lost power, for example at
        # a wall switch, usually returns at its own default and is adapted as a turn-on.
        if (
            overridden and new_on
            and (old_state is None or old_state.state in NO_STATE)
            and has_values(new_state, state.get(ATTR_OVERRIDE_VALUES, {}).get(entity_id))
        ):
            state.get(ATTR_OVERRIDE_VALUES, {}).pop(entity_id, None)
            _notify_entry_state_changed()
            return

        # Light turned off - clear override
        if not new_on:
            _clear_override_for_light(state, entity_id)
            controlled: set[str] = state.get(ATTR_CONTROLLED_LIGHTS, set())
            if entity_id in controlled:
                controlled.discard(entity_id)
                _notify_entry_state_changed()

            return

        # Light turned on - take control
        if new_on and not old_on:
            _clear_override_for_light(state, entity_id)
            adapt_now = state.get(ATTR_TRANSITION_ON_TURN_ON, True)
            if not adapt_now and _level_was_chosen(state, entity_id, new_state):
                _mark_overridden(state, entity_id)
                return
            _mark_control_for_light_once(state, entity_id)

            # Bounded, so a light whose first update sends nothing (both
            # channels off, or a failed command awaiting retry) is judged again.
            state.setdefault(ATTR_TURN_ON_PENDING_UNTIL, {})[entity_id] = (
                _now_ts(hass) + _turn_on_delay(state) + TURN_ON_REPORT_GRACE
            )
            state.setdefault(ATTR_TURN_ON_CONTEXT, {})[entity_id] = getattr(
                getattr(new_state, "context", None), "id", None
            )
            if adapt_now:
                state.setdefault(ATTR_TURN_ON_PENDING, set()).add(entity_id)
                turned_on.add(entity_id)
                _schedule_turn_on_update(state)

            return

        if not state.get(ATTR_ENABLED, True) or not state.get(ATTR_OVERRIDE_DETECTION_READY, False):
            return
        brightness_enabled = bool(state.get(ATTR_BRIGHTNESS_ENABLED, True))
        color_temp_enabled = bool(state.get(ATTR_COLOR_TEMP_ENABLED, True))
        bri_changed = brightness_enabled and _get_brightness_pct_from_state(old_state) != _get_brightness_pct_from_state(new_state)
        ct_changed = color_temp_enabled and _get_kelvin_from_state(old_state) != _get_kelvin_from_state(new_state)
        # A light without a color temperature mode shows even whites as colors.
        hue_changed = color_temp_enabled and color_changed(old_state, new_state)
        if not (bri_changed or ct_changed or hue_changed):
            return

        context = getattr(new_state, "context", None)
        now = _now_ts(hass)
        # Between turning on and the first adapting command there is nothing to
        # compare against. Lights that report the turn-on in steps, such as ZHA
        # groups as their members answer, send updates in this window. They carry
        # the context of the action that turned the light on, so when a person did
        # that, the context ID tells their turn-on from a later change of theirs.
        context_id = getattr(context, "id", None)
        from_turn_on = (
            context_id is not None and context_id == state.get(ATTR_TURN_ON_CONTEXT, {}).get(entity_id)
        )
        if (
            (getattr(context, "user_id", None) is None or from_turn_on)
            and (
                entity_id in state.get(ATTR_TURN_ON_PENDING, set())
                # Not adapted right away, so a level chosen by now is one to keep.
                or (
                    not state.get(ATTR_TRANSITION_ON_TURN_ON, True)
                    and not _level_was_chosen(state, entity_id, new_state)
                )
            )
            and state.get(ATTR_TURN_ON_PENDING_UNTIL, {}).get(entity_id, 0) >= now
        ):
            return

        expected = state.get(ATTR_EXPECTED_CHANGES, {}).get(entity_id, {})
        if expected.get("until", 0) >= now and _matches_expected(
            expected=expected, old_state=old_state, new_state=new_state,
            brightness_enabled=brightness_enabled, color_temp_enabled=color_temp_enabled,
        ):
            return
        # The last target sent: the expected entry, kept after its window, or the
        # values cached after a successful command.
        target = {**state.get(ATTR_LAST_APPLIED, {}).get(entity_id, {})}
        for key in ("brightness_pct", "color_temp_kelvin"):
            if expected.get(key) is not None:
                target[key] = expected[key]
        if _is_device_report(
            target=target, old_state=old_state, new_state=new_state,
            brightness_enabled=brightness_enabled, color_temp_enabled=color_temp_enabled,
        ):
            return
        _LOGGER.debug(
            "PL OVERRIDE DETECTED | entry_id=%s light=%s brightness_pct=%s->%s kelvin=%s->%s "
            "context_user=%s context_parent=%s expected=%s",
            entry.entry_id, entity_id,
            _get_brightness_pct_from_state(old_state), _get_brightness_pct_from_state(new_state),
            _get_kelvin_from_state(old_state), _get_kelvin_from_state(new_state),
            getattr(context, "user_id", None), getattr(context, "parent_id", None), expected or None,
        )
        _mark_overridden(state, entity_id)

    levels = entry_state[ATTR_CHOSEN_LEVELS] = ChosenLevels()
    entry.async_on_unload(hass.bus.async_listen(EVENT_CALL_SERVICE, levels.handle_call))

    # One listener remains active throughout updates and transitions.
    if effective_lights:
        entry_state[ATTR_LIGHT_ON_LISTENER] = async_track_state_change_event(
            hass, effective_lights, _handle_light_state_change
        )

    # The entry owns light scheduling; diagnostic sensors can be disabled safely.
    # Each setup updates at its own fixed offset within the interval, so setups
    # with the same interval do not all send commands at the same moment.
    cancel_update_timer = None

    def _update_interval() -> float:
        return float(entry_state.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL))

    @callback
    def _schedule_next_update(after) -> None:
        nonlocal cancel_update_timer
        when = next_update_time(after, entry.entry_id, _update_interval())

        async def _periodic_update(_now) -> None:
            # Schedule from the planned time: a timer that fires a little early must
            # not pick the same slot again.
            _schedule_next_update(max(dt_util.utcnow(), when))
            await async_update_lights_for_entry(hass, entry.entry_id)

        cancel_update_timer = async_track_point_in_utc_time(hass, _periodic_update, when)

    @callback
    def _stop_update_timer() -> None:
        nonlocal cancel_update_timer
        if cancel_update_timer is not None:
            cancel_update_timer()
            cancel_update_timer = None

    @callback
    def _reschedule_light_updates() -> None:
        _stop_update_timer()
        interval = _update_interval()
        _LOGGER.debug(
            "Periodic Lights update schedule | entry_id=%s interval=%ss offset=%.1fs",
            entry.entry_id, interval, update_offset(entry.entry_id, interval),
        )
        _schedule_next_update(dt_util.utcnow())

    entry_state[ATTR_RESCHEDULE_LIGHT_UPDATES] = _reschedule_light_updates
    entry_state[ATTR_STOP_LIGHT_UPDATES] = _stop_update_timer
    entry.async_on_unload(_stop_update_timer)

    # Until every platform has restored its values, an update would use defaults for some:
    # the wrong ranges, or a disabled setup treated as enabled.
    entry_state[ATTR_RESTORING] = True
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry_state.pop(ATTR_RESTORING, None)
    if entry_state.pop(ATTR_UPDATE_HELD, False):
        hass.async_create_task(async_update_lights_for_entry(hass, entry.entry_id, force=True))
    _reschedule_light_updates()

    # ---- Post-start refresh: area may be incomplete during early startup ----
    def _apply_effective_lights(new_lights: list[str]) -> None:
        st = get_entry_data(hass, entry.entry_id)
        if not st:
            return

        old_lights = list(st.get(CONF_LIGHTS, []) or [])
        if old_lights == new_lights:
            return

        _LOGGER.debug(
            "Periodic Lights POSTSTART REFRESH | entry_id=%s lights: %d -> %d",
            entry.entry_id,
            len(old_lights),
            len(new_lights),
        )

        st[CONF_LIGHTS] = new_lights

        unsub2 = st.get(ATTR_LIGHT_ON_LISTENER)
        if unsub2 is not None:
            unsub2()
            st[ATTR_LIGHT_ON_LISTENER] = None

        if new_lights:
            st[ATTR_LIGHT_ON_LISTENER] = async_track_state_change_event(
                hass, new_lights, _handle_light_state_change
            )

        _notify_entry_state_changed()

    async def _do_poststart_refresh(_now=None) -> None:
        try:
            new_lights = await async_resolve_entry_lights(hass, entry)
            _apply_effective_lights(new_lights)
            async_remove_other_lights_entities(hass, entry, new_lights)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Periodic Lights POSTSTART REFRESH failed | entry_id=%s", entry.entry_id)

    loaded_during_startup = hass.state is not CoreState.running

    @callback
    def _on_started(_hass: HomeAssistant) -> None:
        if loaded_during_startup:
            hass.async_create_task(_do_poststart_refresh())
        else:
            entry.async_on_unload(async_call_later(hass, 5, _do_poststart_refresh))
        entry.async_on_unload(async_call_later(hass, 60, _do_poststart_refresh))

    entry.async_on_unload(async_at_started(hass, _on_started))

    # ---- Keep area and label membership current when registries change ----
    if selection_rules.selects_anything:
        cancel_registry_refresh = None

        @callback
        def _registry_refresh_fired(_now=None) -> None:
            nonlocal cancel_registry_refresh
            cancel_registry_refresh = None
            hass.async_create_task(_do_poststart_refresh())

        @callback
        def _schedule_registry_refresh() -> None:
            # Registry edits often arrive in bursts; resolve the area once.
            nonlocal cancel_registry_refresh
            if cancel_registry_refresh is not None:
                cancel_registry_refresh()
            cancel_registry_refresh = async_call_later(hass, REGISTRY_REFRESH_DELAY, _registry_refresh_fired)

        @callback
        def _cancel_registry_refresh() -> None:
            if cancel_registry_refresh is not None:
                cancel_registry_refresh()

        @callback
        def _on_entity_registry_updated(event) -> None:
            if str(event.data.get("entity_id", "")).startswith("light."):
                _schedule_registry_refresh()

        @callback
        def _on_device_registry_updated(event) -> None:
            data = event.data
            changes = data.get("changes") or {}
            if data.get("action") != "update" or "area_id" in changes or "labels" in changes:
                _schedule_registry_refresh()

        entry.async_on_unload(
            hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _on_entity_registry_updated)
        )
        entry.async_on_unload(
            hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _on_device_registry_updated)
        )
        entry.async_on_unload(_cancel_registry_refresh)

    # Initial refresh so attributes populate quickly after platform add
    _notify_entry_state_changed()

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    entry_state = get_entry_data(hass, entry.entry_id)
    if entry_state:
        cancel_pending_light_updates(entry_state)
        cancel_boost_timer(entry_state)
        end_live_preview_on_unload(entry_state)
        entry_state[ATTR_STOP_LIGHT_UPDATES]()
        # Unsubscribe global on/off listener
        unsub = entry_state.get(ATTR_LIGHT_ON_LISTENER)
        if unsub is not None:
            unsub()
            entry_state[ATTR_LIGHT_ON_LISTENER] = None

    # Home Assistant clears entry.runtime_data once the unload succeeds.
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
"""Live preview: a setup's lights follow settings from the panel until the preview ends.

The settings are an overlay that effective_settings applies, so live control,
the sensors, and the preview image all follow them. Nothing is saved. Ending the
preview removes the overlay and sends the setup's own values again.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_LIVE_PREVIEW,
    ATTR_LIVE_PREVIEW_RESTORE,
    ATTR_LIVE_PREVIEW_SETTINGS,
    CONF_TRANSITION,
    DEFAULT_TRANSITION,
    LIVE_PREVIEW_MAX_TRANSITION,
    LIVE_PREVIEW_SETTLE,
)
from .light_control import async_update_lights_for_entry
from .runtime import get_entry_data


@dataclass
class LivePreviewSession:
    """One panel's preview of one setup."""

    owner: object
    # Called with a reason when the preview ends for any cause but the owner's own stop.
    on_end: Callable[[str], None]
    last_sent: float | None = None
    cancel_pending: CALLBACK_TYPE | None = field(default=None, repr=False)


def _interval(data: dict[str, Any]) -> float:
    """Seconds between preview commands: the capped transition plus time to settle.

    Spacing commands this way keeps a light's reports from one command from
    arriving after the next, where they could be taken for a manual override.
    """
    try:
        transition = float(data.get(CONF_TRANSITION, DEFAULT_TRANSITION))
    except (TypeError, ValueError):
        transition = float(DEFAULT_TRANSITION)
    return min(transition, LIVE_PREVIEW_MAX_TRANSITION) + LIVE_PREVIEW_SETTLE


@callback
def _send(hass: HomeAssistant, entry_id: str, data: dict[str, Any], session: LivePreviewSession) -> None:
    session.cancel_pending = None
    if get_entry_data(hass, entry_id) is not data or data.get(ATTR_LIVE_PREVIEW) is not session:
        return
    session.last_sent = dt_util.utcnow().timestamp()
    hass.async_create_task(async_update_lights_for_entry(hass, entry_id, force=True))


@callback
def _schedule(hass: HomeAssistant, entry_id: str, data: dict[str, Any], session: LivePreviewSession) -> None:
    """Send now if the lights have settled, or once they have; always the latest settings."""
    if session.cancel_pending is not None:
        return
    now = dt_util.utcnow().timestamp()
    wait = 0.0 if session.last_sent is None else session.last_sent + _interval(data) - now
    if wait <= 0:
        _send(hass, entry_id, data, session)
        return

    @callback
    def _fire(_now) -> None:
        _send(hass, entry_id, data, session)

    session.cancel_pending = async_call_later(hass, wait, _fire)


@callback
def _cancel_restore(data: dict[str, Any]) -> None:
    cancel = data.pop(ATTR_LIVE_PREVIEW_RESTORE, None)
    if cancel is not None:
        cancel()


@callback
def _end(data: dict[str, Any]) -> LivePreviewSession | None:
    _cancel_restore(data)
    session = data.pop(ATTR_LIVE_PREVIEW, None)
    data.pop(ATTR_LIVE_PREVIEW_SETTINGS, None)
    if session is not None and session.cancel_pending is not None:
        session.cancel_pending()
        session.cancel_pending = None
    return session


@callback
def async_start_live_preview(
    hass: HomeAssistant,
    entry_id: str,
    settings: dict[str, Any],
    owner: object,
    on_end: Callable[[str], None],
) -> bool:
    """Start a preview, replacing another panel's preview of the same setup."""
    data = get_entry_data(hass, entry_id)
    if data is None:
        return False
    previous = _end(data)
    if previous is not None:
        previous.on_end("replaced")
    session = LivePreviewSession(owner=owner, on_end=on_end)
    if previous is not None:
        # The previous preview's last command may still be settling.
        session.last_sent = previous.last_sent
    data[ATTR_LIVE_PREVIEW] = session
    data[ATTR_LIVE_PREVIEW_SETTINGS] = dict(settings)
    _schedule(hass, entry_id, data, session)
    return True


@callback
def async_update_live_preview(
    hass: HomeAssistant, entry_id: str, settings: dict[str, Any], owner: object
) -> bool:
    """Replace the previewed settings; False if this owner has no preview of the setup."""
    data = get_entry_data(hass, entry_id)
    session = data.get(ATTR_LIVE_PREVIEW) if data is not None else None
    if session is None or session.owner is not owner:
        return False
    data[ATTR_LIVE_PREVIEW_SETTINGS] = dict(settings)
    _schedule(hass, entry_id, data, session)
    return True


@callback
def async_stop_live_preview(hass: HomeAssistant, entry_id: str, owner: object) -> None:
    """End the owner's preview and send the setup's own values again."""
    data = get_entry_data(hass, entry_id)
    if data is None:
        return
    session = data.get(ATTR_LIVE_PREVIEW)
    if session is None or session.owner is not owner:
        return
    _end(data)
    # Restore once the last preview command has settled, for the same reason as _interval.
    now = dt_util.utcnow().timestamp()
    wait = 0.0 if session.last_sent is None else session.last_sent + _interval(data) - now

    @callback
    def _restore(_now=None) -> None:
        data.pop(ATTR_LIVE_PREVIEW_RESTORE, None)
        # A reload in the meantime gives the setup new runtime data and its own update.
        if get_entry_data(hass, entry_id) is data:
            hass.async_create_task(async_update_lights_for_entry(hass, entry_id, force=True))

    if wait <= 0:
        _restore()
    else:
        # Cancelled if the setup unloads or another preview starts first.
        data[ATTR_LIVE_PREVIEW_RESTORE] = async_call_later(hass, wait, _restore)


@callback
def end_live_preview_on_unload(data: dict[str, Any]) -> None:
    """Tell the panel its preview ended because the setup is unloading."""
    session = _end(data)
    if session is not None:
        session.on_end("unloaded")

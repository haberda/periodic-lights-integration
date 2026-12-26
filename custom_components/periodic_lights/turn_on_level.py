"""Tell whether the action that turned a light on asked for a level or color.

The light's state cannot show this, but Home Assistant fires an event for each action,
with its data and the context that the light's state change then carries. Scenes and
light groups turn their lights on with light actions of their own, in the same context.
"""

from __future__ import annotations

from collections import OrderedDict, deque
from typing import Any

from homeassistant.core import callback

_MAX_CONTEXTS = 50  # recent actions to remember, across all lights
_OTHER_TARGETS = frozenset({"area_id", "device_id", "floor_id", "label_id"})
# Data that does not choose how the light looks once it is on.
_NOT_A_LEVEL = _OTHER_TARGETS | {"entity_id", "transition", "flash"}
_BRIGHTNESS = frozenset({"brightness", "brightness_pct", "brightness_step", "brightness_step_pct"})
_BOTH = frozenset({"profile", "white"})  # set the brightness along with the color


def _entity_ids(data: dict[str, Any]) -> frozenset[str] | None:
    """The lights an action names, or None if it may reach others too."""
    ids = data.get("entity_id") or []
    if isinstance(ids, str):
        ids = [part.strip() for part in ids.split(",")]
    if not ids or "all" in ids or any(data.get(key) for key in _OTHER_TARGETS):
        return None
    return frozenset(ids)


class ChosenLevels:
    """Recent light actions that asked for a brightness or a color."""

    def __init__(self) -> None:
        self._actions: OrderedDict[str, list[tuple[frozenset[str] | None, bool, bool]]] = OrderedDict()
        self._own: deque[str] = deque(maxlen=_MAX_CONTEXTS)

    def ignore(self, context: Any) -> None:
        """Leave out an action that this integration is about to take."""
        self._own.append(getattr(context, "id", None))

    @callback
    def handle_call(self, event: Any) -> None:
        """Note a light action from Home Assistant's call_service event."""
        if event.data.get("domain") != "light" or event.data.get("service") not in ("turn_on", "toggle"):
            return
        data = event.data.get("service_data") or {}
        chosen = data.keys() - _NOT_A_LEVEL
        if not chosen or event.context.id in self._own:
            return
        action = (_entity_ids(data), bool(chosen & (_BRIGHTNESS | _BOTH)), bool(chosen - _BRIGHTNESS))
        self._actions.setdefault(event.context.id, []).append(action)
        self._actions.move_to_end(event.context.id)
        while len(self._actions) > _MAX_CONTEXTS:
            self._actions.popitem(last=False)

    def chosen_for(self, context: Any, light_id: str, *, brightness: bool, color: bool) -> bool:
        """Return whether the action behind a context chose a level for this light.

        brightness and color say which of the two the setup controls; a choice of the
        other one does not conflict with it.
        """
        return any(
            (ids is None or light_id in ids) and ((brightness and has_brightness) or (color and has_color))
            for ids, has_brightness, has_color in self._actions.get(getattr(context, "id", None), ())
        )

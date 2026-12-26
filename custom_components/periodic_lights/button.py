from __future__ import annotations

from homeassistant.components import logbook
from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    ATTR_OVERRIDDEN_LIGHTS,
    ATTR_OVERRIDE_VALUES,
    ATTR_EXPECTED_CHANGES,
    ATTR_LAST_APPLIED,
    ATTR_CONTROLLED_LIGHTS,
    DOMAIN,
    CONF_LIGHTS,
    SIGNAL_REFRESH_ENTITIES,
)
from .runtime import get_entry_data
from .entity import PeriodicLightsEntity, PeriodicLightsLightEntity, async_add_light_entities
from .light_control import async_update_lights_for_entry

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    name = entry.title
    async_add_light_entities(
        hass, entry, async_add_entities,
        lambda light_id: [PeriodicLightsClearLightOverrideButton(hass, entry.entry_id, name, light_id)],
        [PeriodicLightsClearOverridesButton(hass, entry.entry_id, name)],
    )


class _ClearOverrides(PeriodicLightsEntity, ButtonEntity):
    """Base for buttons that give lights back to the setup and update them."""

    _attr_icon = "mdi:restore"

    def _name_for(self, entity_id: str) -> str:
        st = self.hass.states.get(entity_id)
        return st.name if st and st.name else entity_id

    def _logbook_under_control(self, light_id: str) -> None:
        logbook.async_log_entry(
            self.hass,
            name="Periodic Lights",
            message=f"{self._setup_name}: Periodic Lights now controlling {self._name_for(light_id)}",
            domain=DOMAIN,
            entity_id=light_id,
        )

    async def _clear(self, only: set[str] | None = None) -> None:
        """Clear the overrides of these lights, or of all the setup's lights."""
        state = get_entry_data(self.hass, self._entry_id)
        if not state:
            return

        lights = set(state.get(CONF_LIGHTS) or ())
        if only is not None:
            lights &= only
        overridden: set[str] = state.setdefault(ATTR_OVERRIDDEN_LIGHTS, set())
        controlled: set[str] = state.setdefault(ATTR_CONTROLLED_LIGHTS, set())
        for light_id in lights:
            was_overridden = light_id in overridden
            overridden.discard(light_id)
            for key in (ATTR_OVERRIDE_VALUES, ATTR_EXPECTED_CHANGES, ATTR_LAST_APPLIED):
                state.get(key, {}).pop(light_id, None)
            # Let the next takeover be logged again.
            controlled.discard(light_id)
            light = self.hass.states.get(light_id)
            if was_overridden and light is not None and light.state == "on":
                self._logbook_under_control(light_id)

        # Refresh switch attributes immediately (so UI updates right away)
        async_dispatcher_send(self.hass, f"{SIGNAL_REFRESH_ENTITIES}_{self._entry_id}")

        # Force update immediately (blocking here is OK; it's a button press)
        await async_update_lights_for_entry(self.hass, self._entry_id, force=True, only=only)

        # Refresh again after update
        async_dispatcher_send(self.hass, f"{SIGNAL_REFRESH_ENTITIES}_{self._entry_id}")


class PeriodicLightsClearOverridesButton(_ClearOverrides):
    """Clear every override in the setup."""

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str) -> None:
        self.hass = hass
        self._entry_id = entry_id
        self._setup_name = setup_name

        self._attr_name = "Clear overrides and update"
        self._attr_unique_id = f"{DOMAIN}_{entry_id}_clear_overrides"

    async def async_press(self) -> None:
        await self._clear()


class PeriodicLightsClearLightOverrideButton(PeriodicLightsLightEntity, _ClearOverrides):
    """Clear the override of one light."""

    _attr_entity_registry_enabled_default = False  # like the other per-light controls

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str, light_id: str) -> None:
        self.hass = hass
        self._entry_id = entry_id
        self._setup_name = setup_name
        self._light_id = light_id
        self._set_light_name("clear override")
        self._attr_unique_id = f"{DOMAIN}_{entry_id}_{light_id.replace('.', '_')}_perlight_clear_override"

    async def async_press(self) -> None:
        await self._clear({self._light_id})

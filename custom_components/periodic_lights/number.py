from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoredExtraData, RestoreEntity

from .const import (
    ATTR_BOOST_DURATION,
    ATTR_BOOST_SHAPING_PARAM,
    ATTR_RESCHEDULE_LIGHT_UPDATES,
    DOMAIN,
    CONF_NAME,
    CONF_LIGHTS,
    CONF_MIN_BRIGHTNESS,
    CONF_MAX_BRIGHTNESS,
    CONF_MIN_KELVIN,
    CONF_MAX_KELVIN,
    CONF_UPDATE_INTERVAL,
    CONF_TRANSITION,
    ATTR_LIGHT_SETTINGS,
    ATTR_SHAPING_PARAM,
)
from .runtime import get_entry_data
from .entity import PeriodicLightsEntity, PeriodicLightsLightEntity
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from .const import SIGNAL_REFRESH_ENTITIES

from .light_control import async_update_lights_for_entry


from .temperature_entities import TemperatureCurveNumber


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up number (input) entities for a config entry."""
    async_add_entities([
        TemperatureCurveNumber(hass, entry.entry_id, entry.title, 'temperature_shaping_param', 'Temperature shaping parameter'),
    ])
    all_data = entry.runtime_data
    setup_name = entry.data.get(CONF_NAME, entry.title)
    lights: list[str] = all_data.get(CONF_LIGHTS, [])

    entities: list[NumberEntity] = []

    # Global inputs (per setup)
    entities.extend(
        [
            PeriodicLightsMinBrightnessNumber(hass, entry.entry_id, setup_name),
            PeriodicLightsMaxBrightnessNumber(hass, entry.entry_id, setup_name),
            PeriodicLightsMinKelvinNumber(hass, entry.entry_id, setup_name),
            PeriodicLightsMaxKelvinNumber(hass, entry.entry_id, setup_name),
            PeriodicLightsUpdateIntervalNumber(hass, entry.entry_id, setup_name),
            PeriodicLightsTransitionNumber(hass, entry.entry_id, setup_name),
            PeriodicLightsShapingParamNumber(hass, entry.entry_id, setup_name),
            PeriodicLightsBoostShapingParamNumber(hass, entry.entry_id, setup_name),
            PeriodicLightsBoostDurationNumber(hass, entry.entry_id, setup_name),
        ]
    )

    # Per-light inputs (per light, disabled by default)
    for light_id in lights:
        entities.extend(
            [
                PerLightMinBrightnessNumber(hass, entry.entry_id, setup_name, light_id),
                PerLightMaxBrightnessNumber(hass, entry.entry_id, setup_name, light_id),
                PerLightMinKelvinNumber(hass, entry.entry_id, setup_name, light_id),
                PerLightMaxKelvinNumber(hass, entry.entry_id, setup_name, light_id),
            ]
        )

    async_add_entities(entities)


# ---------- Base classes ----------


class _BasePeriodicNumber(PeriodicLightsEntity, RestoreEntity, NumberEntity):
    """Base class for Periodic Lights global number inputs."""

    # The device carries the setup name; entity names must not repeat it.
    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX  # input field
    _changes_targets = False  # whether a new value is sent to the lights right away

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        setup_name: str,
        key: str,
        name_suffix: str,
        unique_suffix: str,
    ) -> None:
        self.hass = hass
        self._entry_id = entry_id
        self._setup_name = setup_name
        self._key = key

        self._attr_name = name_suffix
        self._attr_unique_id = f"{DOMAIN}_{entry_id}_{unique_suffix}"

        # Initial value from runtime data (seeded in __init__.py)
        entry_data = self.entry_data
        initial = entry_data.get(self._key)
        self._attr_native_value = float(initial) if initial is not None else None


    async def async_added_to_hass(self) -> None:
        """Restore last value and push it back into runtime data."""
        await super().async_added_to_hass()

        last_state = await self.async_get_last_state()
        if last_state is None or last_state.state in ("unknown", "unavailable"):
            return

        try:
            value = float(last_state.state)
        except (TypeError, ValueError):
            return

        data = get_entry_data(self.hass, self._entry_id)
        if data is not None:
            data[self._key] = value
            if self._key == CONF_UPDATE_INTERVAL:
                reschedule = data.get(ATTR_RESCHEDULE_LIGHT_UPDATES)
                if reschedule is not None:
                    reschedule()

        self._attr_native_value = value
        self.async_write_ha_state()
        async_dispatcher_send(self.hass, f"{SIGNAL_REFRESH_ENTITIES}_{self._entry_id}")

    async def async_set_native_value(self, value: float) -> None:
        """Update the input and stored config."""
        data = get_entry_data(self.hass, self._entry_id)
        if data is not None:
            data[self._key] = value
            if self._key == CONF_UPDATE_INTERVAL:
                reschedule = data.get(ATTR_RESCHEDULE_LIGHT_UPDATES)
                if reschedule is not None:
                    reschedule()

        self._attr_native_value = value
        self.async_write_ha_state()
        async_dispatcher_send(self.hass, f"{SIGNAL_REFRESH_ENTITIES}_{self._entry_id}")
        if self._changes_targets:
            self.hass.async_create_task(
                async_update_lights_for_entry(self.hass, self._entry_id, force=True)
            )


class _BasePerLightNumber(PeriodicLightsLightEntity, RestoreEntity, NumberEntity):
    """Base class for per-light number inputs."""

    # Named from the light alone; the device carries the setup name.
    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX  # input field
    _attr_entity_registry_enabled_default = False  # disabled until explicitly enabled

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        setup_name: str,
        light_id: str,
        key: str,
        global_key: str,
        name_suffix: str,
        unique_suffix: str,
    ) -> None:
        self.hass = hass
        self._entry_id = entry_id
        self._setup_name = setup_name
        self._light_id = light_id
        self._key = key
        self._global_key = global_key

        self._set_light_name(name_suffix)

        safe_light_id = light_id.replace(".", "_")
        self._attr_unique_id = f"{DOMAIN}_{entry_id}_{safe_light_id}_{unique_suffix}"


    def _own_settings(self) -> dict[str, Any]:
        """This light's own limits; a key is present only once its value has been set."""
        return self.entry_data.setdefault(ATTR_LIGHT_SETTINGS, {}).setdefault(self._light_id, {})

    @property
    def native_value(self) -> float | None:
        """The light's own limit, or the setup's while none has been set."""
        value = self._own_settings().get(self._key, self.entry_data.get(self._global_key))
        return float(value) if value is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose which light this input applies to."""
        return {
            "light": self._light_id,
        }

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        """Store whether the value is the light's own, which the state does not show."""
        return RestoredExtraData({"own_value": self._key in self._own_settings()})

    async def async_added_to_hass(self) -> None:
        """Restore the light's own limit, if it had one, and follow the setup's otherwise."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, f"{SIGNAL_REFRESH_ENTITIES}_{self._entry_id}", self._handle_refresh
            )
        )

        last_state = await self.async_get_last_state()
        if last_state is None or last_state.state in ("unknown", "unavailable"):
            return

        try:
            value = float(last_state.state)
        except (TypeError, ValueError):
            return

        extra = await self.async_get_last_extra_data()
        if extra is not None:
            own_value = bool(extra.as_dict().get("own_value"))
        else:
            # Saved before 0.6.5, which did not record this. A value equal to the setup's
            # was most likely never set. The setup's own entities come first in this
            # platform, so they have restored their values.
            own_value = value != self.entry_data.get(self._global_key)
        if not own_value:
            return

        self._own_settings()[self._key] = value
        self.async_write_ha_state()
        async_dispatcher_send(self.hass, f"{SIGNAL_REFRESH_ENTITIES}_{self._entry_id}")

    @callback
    def _handle_refresh(self) -> None:
        self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        """Give the light its own limit."""
        self._own_settings()[self._key] = value
        self.async_write_ha_state()
        async_dispatcher_send(self.hass, f"{SIGNAL_REFRESH_ENTITIES}_{self._entry_id}")
        self.hass.async_create_task(
            async_update_lights_for_entry(self.hass, self._entry_id, force=True, only={self._light_id})
        )


# ---------- Global inputs (per setup) ----------


class PeriodicLightsMinBrightnessNumber(_BasePeriodicNumber):
    """Input for minimum brightness (%)."""

    _changes_targets = True
    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value = 0.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            CONF_MIN_BRIGHTNESS,
            "Minimum brightness",
            "min_brightness",
        )


class PeriodicLightsMaxBrightnessNumber(_BasePeriodicNumber):
    """Input for maximum brightness (%)."""

    _changes_targets = True
    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value = 0.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            CONF_MAX_BRIGHTNESS,
            "Maximum brightness",
            "max_brightness",
        )


class PeriodicLightsMinKelvinNumber(_BasePeriodicNumber):
    """Input for minimum color temperature (K)."""

    _changes_targets = True
    _attr_native_unit_of_measurement = "K"
    _attr_native_min_value = 1500.0
    _attr_native_max_value = 6500.0
    _attr_native_step = 50.0

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            CONF_MIN_KELVIN,
            "Minimum color temperature",
            "min_kelvin",
        )


class PeriodicLightsMaxKelvinNumber(_BasePeriodicNumber):
    """Input for maximum color temperature (K)."""

    _changes_targets = True
    _attr_native_unit_of_measurement = "K"
    _attr_native_min_value = 1500.0
    _attr_native_max_value = 6500.0
    _attr_native_step = 50.0

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            CONF_MAX_KELVIN,
            "Maximum color temperature",
            "max_kelvin",
        )


class PeriodicLightsUpdateIntervalNumber(_BasePeriodicNumber):
    """Input for update interval (seconds)."""

    _attr_native_unit_of_measurement = "s"
    _attr_native_min_value = 10.0
    _attr_native_max_value = 3600.0
    _attr_native_step = 10.0

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            CONF_UPDATE_INTERVAL,
            "Update interval",
            "update_interval",
        )


class PeriodicLightsTransitionNumber(_BasePeriodicNumber):
    """Input for transition duration (seconds)."""

    _attr_native_unit_of_measurement = "s"
    _attr_native_min_value = 0.0
    _attr_native_max_value = 600.0
    _attr_native_step = 1.0

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            CONF_TRANSITION,
            "Transition",
            "transition",
        )


class PeriodicLightsShapingParamNumber(_BasePeriodicNumber):
    """Input for curve shaping parameter (dimensionless)."""

    _changes_targets = True
    _attr_native_min_value = 0.1
    _attr_native_max_value = 5.0
    _attr_native_step = 0.1

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            ATTR_SHAPING_PARAM,
            "Shaping parameter",
            "shaping_param",
        )


class PeriodicLightsBoostShapingParamNumber(PeriodicLightsShapingParamNumber):
    """Shaping parameter used while boost is active."""

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str) -> None:
        _BasePeriodicNumber.__init__(
            self,
            hass,
            entry_id,
            setup_name,
            ATTR_BOOST_SHAPING_PARAM,
            "Boost shaping parameter",
            "boost_shaping_param",
        )


class PeriodicLightsBoostDurationNumber(_BasePeriodicNumber):
    """How long boost lasts; 0 keeps it on until it is turned off."""

    _attr_native_unit_of_measurement = "min"
    _attr_native_min_value = 0.0
    _attr_native_max_value = 1440.0
    _attr_native_step = 5.0

    def __init__(self, hass: HomeAssistant, entry_id: str, setup_name: str) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            ATTR_BOOST_DURATION,
            "Boost duration",
            "boost_duration",
        )


# ---------- Per-light inputs (per light) ----------


class PerLightMinBrightnessNumber(_BasePerLightNumber):
    """Per-light input for minimum brightness (%)."""

    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value = 0.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        setup_name: str,
        light_id: str,
    ) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            light_id,
            key=CONF_MIN_BRIGHTNESS,
            global_key=CONF_MIN_BRIGHTNESS,
            name_suffix="min brightness",
            unique_suffix="perlight_min_brightness",
        )


class PerLightMaxBrightnessNumber(_BasePerLightNumber):
    """Per-light input for maximum brightness (%)."""

    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value = 0.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        setup_name: str,
        light_id: str,
    ) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            light_id,
            key=CONF_MAX_BRIGHTNESS,
            global_key=CONF_MAX_BRIGHTNESS,
            name_suffix="max brightness",
            unique_suffix="perlight_max_brightness",
        )


class PerLightMinKelvinNumber(_BasePerLightNumber):
    """Per-light input for minimum color temperature (K)."""

    _attr_native_unit_of_measurement = "K"
    _attr_native_min_value = 1500.0
    _attr_native_max_value = 6500.0
    _attr_native_step = 50.0

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        setup_name: str,
        light_id: str,
    ) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            light_id,
            key=CONF_MIN_KELVIN,
            global_key=CONF_MIN_KELVIN,
            name_suffix="min color temp",
            unique_suffix="perlight_min_kelvin",
        )


class PerLightMaxKelvinNumber(_BasePerLightNumber):
    """Per-light input for maximum color temperature (K)."""

    _attr_native_unit_of_measurement = "K"
    _attr_native_min_value = 1500.0
    _attr_native_max_value = 6500.0
    _attr_native_step = 50.0

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        setup_name: str,
        light_id: str,
    ) -> None:
        super().__init__(
            hass,
            entry_id,
            setup_name,
            light_id,
            key=CONF_MAX_KELVIN,
            global_key=CONF_MAX_KELVIN,
            name_suffix="max color temp",
            unique_suffix="perlight_max_kelvin",
        )

"""Churning attributes stay on the live state and are marked unrecorded."""
from .test_setup import make_entry, setup

CURVE = {"phase", "shaped_pct", "sunrise", "sunset", "midday", "night_midpoint"}
EXPECTED = {
    "sensor.dining_room_desired_brightness": (CURVE, {"min_brightness", "max_brightness"}),
    "sensor.dining_room_desired_color_temperature": (CURVE, {"min_kelvin", "max_kelvin"}),
    "sensor.dining_room_living_lamp_adaptation": (
        {"target_brightness_pct", "target_color_temp_kelvin", "last_command_sent"},
        {"light", "brightness_control", "color_temperature_control"},
    ),
    "switch.dining_room_enabled": (
        {"controlled_lights", "controlled_light_names"},
        {"lights", "light_names", "overridden_lights", "overridden_light_names"},
    ),
}


async def test_churning_attributes_are_live_but_unrecorded(hass, house):
    await setup(hass, make_entry(hass))
    for entity_id, (unrecorded, recorded) in EXPECTED.items():
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        excluded = state.state_info["unrecorded_attributes"]
        assert unrecorded <= excluded, entity_id
        assert not recorded & excluded, entity_id
        # The live state, which the UI and templates read, still has all of them.
        assert unrecorded <= state.attributes.keys(), entity_id
        assert recorded <= state.attributes.keys(), entity_id

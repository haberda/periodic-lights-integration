"""What the logbook says about who controls a light."""
from homeassistant.components.logbook import EVENT_LOGBOOK_ENTRY
from pytest_homeassistant_custom_component.common import async_capture_events

from .lights import FakeLight
from .test_override_lifetime import setup_room, turn_on


async def test_a_disabled_setup_does_not_claim_a_light(hass, freezer):
    await setup_room(hass, freezer, FakeLight("lamp"))
    entries = async_capture_events(hass, EVENT_LOGBOOK_ENTRY)

    def claims():
        return sum("now controlling" in event.data["message"] for event in entries)

    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.room_enabled"}, blocking=True)
    await turn_on(hass, freezer)
    assert claims() == 0

    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.room_enabled"}, blocking=True)
    await hass.async_block_till_done()
    assert claims() == 1

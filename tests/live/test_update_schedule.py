"""Each setup's periodic update runs at its own offset, inside a real Home Assistant."""
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.config_entries import ConfigEntryState
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

import custom_components.periodic_lights as integration
from custom_components.periodic_lights.const import DOMAIN
from custom_components.periodic_lights.update_schedule import next_update_time, update_offset

START = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)


@pytest.fixture
def ticks(monkeypatch):
    """Entry IDs of periodic updates, in order. Other updates are forced; these are not."""
    seen = []
    real = integration.async_update_lights_for_entry

    async def spy(hass, entry_id, *, force=False):
        if not force:
            seen.append(entry_id)
        await real(hass, entry_id, force=force)

    monkeypatch.setattr(integration, "async_update_lights_for_entry", spy)
    return seen


def add_entry(hass, entry_id, name):
    entry = MockConfigEntry(
        domain=DOMAIN, title=name, unique_id=name, entry_id=entry_id,
        data={"name": name, "manual_lights": ["light.living_lamp"], "transition": 0},
    )
    entry.add_to_hass(hass)
    return entry


async def fire(hass, freezer, when):
    freezer.move_to(when)
    async_fire_time_changed(hass, when)
    await hass.async_block_till_done()


async def test_setups_with_the_same_interval_update_at_different_times(hass, house, freezer, ticks):
    freezer.move_to(START)
    a = add_entry(hass, "01JA0000000000000000000001", "Ceiling lights")
    b = add_entry(hass, "01JA0000000000000000000002", "Accent lights")
    # Setting up the integration sets up both entries.
    assert await hass.config_entries.async_setup(a.entry_id)
    await hass.async_block_till_done()
    assert a.state is b.state is ConfigEntryState.LOADED
    assert update_offset(a.entry_id, 300) != update_offset(b.entry_id, 300)

    first, second = sorted(
        (next_update_time(START, e.entry_id, 300), e.entry_id) for e in (a, b)
    )
    assert first[0] < second[0]
    await fire(hass, freezer, first[0] + timedelta(milliseconds=100))
    assert ticks == [first[1]]
    await fire(hass, freezer, second[0] + timedelta(milliseconds=100))
    assert ticks == [first[1], second[1]]
    # One interval later each runs again, in the same order.
    await fire(hass, freezer, first[0] + timedelta(seconds=300, milliseconds=100))
    assert ticks == [first[1], second[1], first[1]]
    await fire(hass, freezer, second[0] + timedelta(seconds=300, milliseconds=100))
    assert ticks == [first[1], second[1], first[1], second[1]]


async def test_the_offset_survives_a_reload(hass, house, freezer, ticks):
    freezer.move_to(START)
    entry = add_entry(hass, "01JA0000000000000000000003", "Kitchen ceiling")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    expected = next_update_time(START, entry.entry_id, 300)

    # A reload partway through the interval keeps the same update time.
    freezer.move_to(START + (expected - START) / 2)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await fire(hass, freezer, expected - timedelta(seconds=1))
    assert ticks == []
    await fire(hass, freezer, expected + timedelta(milliseconds=100))
    assert ticks == [entry.entry_id]


async def test_changing_the_interval_replaces_the_schedule(hass, house, freezer, ticks):
    freezer.move_to(START)
    entry = add_entry(hass, "01JA0000000000000000000004", "Common room lamps")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": "number.common_room_lamps_update_interval", "value": 60}, blocking=True,
    )
    await hass.async_block_till_done()
    first = next_update_time(START, entry.entry_id, 60)

    # Step through ten minutes in 5-second increments: one update per minute, each
    # at the new offset, and nothing from the old 300-second schedule.
    now = START
    while now < START + timedelta(minutes=10):
        now += timedelta(seconds=5)
        await fire(hass, freezer, now)
    expected = 0
    when = first
    while when <= now:
        expected += 1
        when += timedelta(seconds=60)
    assert len(ticks) == expected == 10


async def test_unloading_leaves_no_update_timer(hass, house, freezer, ticks):
    freezer.move_to(START)
    entry = add_entry(hass, "01JA0000000000000000000005", "Private room lamps")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    pending = [
        handle for handle in hass.loop._scheduled
        if not handle.cancelled() and "periodic_lights" in repr(handle)
    ]
    assert pending == []
    await fire(hass, freezer, START + timedelta(minutes=10))
    assert ticks == []

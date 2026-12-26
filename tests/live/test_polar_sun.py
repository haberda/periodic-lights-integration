"""The solar cycle where the sun is about to stay down, or up, for weeks."""
from datetime import datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.periodic_lights.solar_curve import daily_pct

# sun.sun's next events, in UTC. Before the last sunset the next sunrise is weeks away,
# and before the last sunrise the next sunset is. Both an odd and an even number of days.
CASES = {
    "polar night, odd": ("2026-11-25T09:00", "2027-01-15T09:45", "2026-11-25T10:20", "2026-11-25T09:34"),
    "polar night, even": ("2026-11-25T09:00", "2027-01-16T09:45", "2026-11-25T10:20", "2026-11-25T09:34"),
    "polar night, after noon": ("2026-11-25T10:00", "2027-01-15T09:45", "2026-11-25T10:20", "2026-11-26T09:35"),
    "midnight sun, odd": ("2026-05-17T22:20", "2026-05-17T23:10", "2026-07-26T22:40", "2026-05-18T10:40"),
    "midnight sun, even": ("2026-05-17T22:20", "2026-05-17T23:10", "2026-07-27T22:40", "2026-05-18T10:40"),
    "ordinary day": ("2026-03-20T09:00", "2026-03-21T05:00", "2026-03-20T17:10", "2026-03-20T11:05"),
}


@pytest.mark.parametrize("case", CASES)
async def test_curve_peaks_at_solar_noon(hass, freezer, case):
    now, rising, setting, noon = (datetime.fromisoformat(f"{value}+00:00") for value in CASES[case])
    freezer.move_to(now)
    hass.states.async_set("sun.sun", "above_horizon", {
        "next_rising": rising.isoformat(), "next_setting": setting.isoformat(), "next_noon": noon.isoformat(),
    })
    phase, cycle = daily_pct(hass)

    hours_from_noon = ((now - noon) / timedelta(hours=1) + 12) % 24 - 12
    assert (phase - 0.5) * 24 == pytest.approx(hours_from_noon, abs=0.2)
    # The day shown in the attributes is this one.
    assert cycle.sunrise < cycle.midday < cycle.sunset < cycle.night_midpoint
    assert abs(cycle.midday - dt_util.as_local(now)) < timedelta(days=1)

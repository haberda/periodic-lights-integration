from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers.sun import get_astral_observer
from homeassistant.util import dt as dt_util


@dataclass
class SolarCycle:
    """Simple container for solar timing information."""

    sunrise: datetime
    sunset: datetime
    midday: datetime
    night_midpoint: datetime


_DAY = timedelta(days=1)


def _cycle_from(sunrise: datetime, sunset: datetime, noon: datetime | None = None) -> SolarCycle:
    """Derive midday and the night midpoint from one day's sunrise and sunset.

    Where the sun is about to stay down or up for weeks, the next sunrise and sunset
    are that far apart, and the point halfway between them can be midnight. The nearer
    one is today's; the other is then placed opposite it around solar noon.
    """
    if noon is not None and abs(sunset - sunrise) > _DAY:
        if sunset < sunrise:
            noon = sunset - (sunset - noon) % _DAY
            sunrise = noon - (sunset - noon)
        else:
            noon = sunrise + (noon - sunrise) % _DAY
            sunset = noon + (noon - sunrise)

    # If sunrise > sunset, sunrise is probably tomorrow; shift it back a day.
    if sunrise > sunset:
        sunrise = sunrise - timedelta(days=1)

    midday = sunrise + (sunset - sunrise) / 2
    next_sunrise = sunrise + timedelta(days=1)
    night_midpoint = sunset + (next_sunrise - sunset) / 2

    return SolarCycle(
        sunrise=dt_util.as_local(sunrise),
        sunset=dt_util.as_local(sunset),
        midday=dt_util.as_local(midday),
        night_midpoint=dt_util.as_local(night_midpoint),
    )


def _fallback_cycle(hass: HomeAssistant) -> SolarCycle:
    """Fallback 6–18 'sun' if the sun integration is missing."""
    now_local = dt_util.as_local(dt_util.utcnow())
    day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    return _cycle_from(day_start + timedelta(hours=6), day_start + timedelta(hours=18))


def _get_solar_cycle(hass: HomeAssistant) -> SolarCycle:
    """Derive a reasonable 'today' solar cycle from sun.sun."""
    sun_state = hass.states.get("sun.sun")
    if sun_state is None:
        return _fallback_cycle(hass)

    attrs = sun_state.attributes
    next_rising = attrs.get("next_rising")
    next_setting = attrs.get("next_setting")

    if next_rising is None or next_setting is None:
        return _fallback_cycle(hass)

    if isinstance(next_rising, str):
        sunrise = dt_util.parse_datetime(next_rising)
    else:
        sunrise = next_rising

    if isinstance(next_setting, str):
        sunset = dt_util.parse_datetime(next_setting)
    else:
        sunset = next_setting

    if sunrise is None or sunset is None:
        return _fallback_cycle(hass)

    noon = attrs.get("next_noon")
    if isinstance(noon, str):
        noon = dt_util.parse_datetime(noon)
    return _cycle_from(sunrise, sunset, noon)


def solar_cycle_for_date(hass: HomeAssistant, day: date) -> SolarCycle:
    """Return the solar cycle for a local date at Home Assistant's location.

    Today uses the cycle live control uses, so a simulated today matches the lights.
    Other dates are calculated. Days without a sunrise or sunset get one six hours
    either side of solar noon, which live control's curve is also centered on then.
    """
    if day == dt_util.now().date():
        return _get_solar_cycle(hass)
    day_start = dt_util.start_of_local_day(day)
    import astral.sun  # noqa: PLC0415  # Home Assistant imports astral lazily too.

    observer = get_astral_observer(hass)
    try:
        sunrise = astral.sun.sunrise(observer, day, tzinfo=day_start.tzinfo)
        sunset = astral.sun.sunset(observer, day, tzinfo=day_start.tzinfo)
    except ValueError:
        noon = astral.sun.noon(observer, day, tzinfo=day_start.tzinfo)
        return _cycle_from(noon - timedelta(hours=6), noon + timedelta(hours=6))
    return _cycle_from(sunrise, sunset)


def daily_pct(hass: HomeAssistant) -> tuple[float, SolarCycle]:
    """Return an unshaped daily phase in [0,1] and the solar cycle.

    Definition:
      * 0.0  → solar midnight (night midpoint between sunset and next sunrise)
      * 0.5  → solar midday   (midpoint between sunrise and sunset)
      * 1.0  → next solar midnight

    The phase increases linearly with time over 24h and is continuous.
    """
    cycle = _get_solar_cycle(hass)
    now_local = dt_util.as_local(dt_util.utcnow())

    seconds_from_night_mid = (now_local - cycle.night_midpoint).total_seconds()
    phase = (seconds_from_night_mid / (24 * 3600.0)) % 1.0
    if phase < 0.0:
        phase += 1.0

    return phase, cycle
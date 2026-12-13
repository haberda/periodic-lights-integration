"""The Periodic Lights sidebar panel: a simulator that draws from periodic_lights/simulate."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import DOMAIN

PANEL_URL_PATH = "periodic-lights"
PANEL_ELEMENT = "periodic-lights-panel"
STATIC_URL = f"/{DOMAIN}_static"
PANEL_DIR = Path(__file__).parent / "panel"


async def async_register_panel(hass: HomeAssistant) -> None:
    """Serve the panel's files and add it to the sidebar for administrators.

    Runs once per Home Assistant start. The frontend is an after-dependency, so
    without it (as in the test harness) the files are served but no panel is added.
    """
    await hass.http.async_register_static_paths(
        # Not cached: the version in the module URL changes with each release, but a
        # long cache would hide local edits between releases.
        [StaticPathConfig(STATIC_URL, str(PANEL_DIR), cache_headers=False)]
    )
    if "frontend" not in hass.config.components:
        return
    from homeassistant.components import panel_custom  # noqa: PLC0415

    integration = await async_get_integration(hass, DOMAIN)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_ELEMENT,
        sidebar_title="Periodic Lights",
        sidebar_icon="mdi:sun-clock",
        module_url=f"{STATIC_URL}/{PANEL_ELEMENT}.js?v={integration.version}",
        require_admin=True,
    )

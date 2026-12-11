"""The sidebar panel: its files and its registration."""
from unittest.mock import AsyncMock, patch

from homeassistant.loader import async_get_integration
from homeassistant.setup import async_setup_component

from custom_components.periodic_lights.const import DOMAIN
from custom_components.periodic_lights.panel import PANEL_ELEMENT, STATIC_URL


async def test_panel_module_is_served(hass, hass_client):
    assert await async_setup_component(hass, DOMAIN, {})
    client = await hass_client()
    response = await client.get(f"{STATIC_URL}/{PANEL_ELEMENT}.js")
    assert response.status == 200
    assert f'customElements.define("{PANEL_ELEMENT}"' in await response.text()


async def test_panel_is_added_for_administrators_when_the_frontend_runs(hass):
    # The test harness has no frontend; pretend it is loaded and capture the call.
    hass.config.components.add("frontend")
    with patch("homeassistant.components.panel_custom.async_register_panel", AsyncMock()) as register:
        assert await async_setup_component(hass, DOMAIN, {})
    version = (await async_get_integration(hass, DOMAIN)).version
    register.assert_awaited_once()
    kwargs = register.await_args.kwargs
    assert kwargs["frontend_url_path"] == "periodic-lights"
    assert kwargs["webcomponent_name"] == PANEL_ELEMENT
    assert kwargs["require_admin"] is True
    assert kwargs["module_url"] == f"{STATIC_URL}/{PANEL_ELEMENT}.js?v={version}"


async def test_no_panel_without_the_frontend(hass):
    with patch("homeassistant.components.panel_custom.async_register_panel", AsyncMock()) as register:
        assert await async_setup_component(hass, DOMAIN, {})
    register.assert_not_awaited()

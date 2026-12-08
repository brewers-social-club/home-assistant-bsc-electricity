"""Serve the bundled hourly card and let Home Assistant load its module."""

from pathlib import Path

from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import DOMAIN, VERSION

CARD_URL = f"/{DOMAIN}/bsc-electricity-hourly-card.js"
_DATA_REGISTERED = f"{DOMAIN}_frontend_registered"


async def async_setup_frontend(hass: HomeAssistant) -> None:
    """Register once per HA process, including when several entries are loaded."""
    if hass.data.get(_DATA_REGISTERED):
        return
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                CARD_URL,
                str(Path(__file__).parent / "www" / "bsc-electricity-hourly-card.js"),
                False,
            )
        ]
    )
    module_url = f"{CARD_URL}?v={VERSION}"
    frontend.add_extra_js_url(hass, module_url)
    hass.data[_DATA_REGISTERED] = module_url

"""Local cost calculation on top of an existing TIC standard integration."""

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .coordinator import CostManager

PLATFORMS = [Platform.SENSOR, Platform.BUTTON]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Load the local cost card and its history commands once."""
    from .frontend import async_setup_frontend
    from .hourly_api import async_setup as async_setup_hourly_api
    from .periods_api import async_setup as async_setup_periods_api

    await async_setup_frontend(hass)
    async_setup_hourly_api(hass)
    async_setup_periods_api(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    from .archive import ArchiveManager
    from .frontend import async_setup_frontend

    # Reconcile the card resource on entry reloads as well as full restarts.
    await async_setup_frontend(hass)
    manager = CostManager(hass, entry)
    await manager.async_start()
    entry.runtime_data = manager
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await manager.async_stop()
        raise
    manager.archive = ArchiveManager(hass, entry)
    try:
        await manager.archive.async_start()
    except Exception:
        _LOGGER.exception(
            "L'archive des vues jour/mois n'a pas pu démarrer ; le suivi des coûts reste actif"
        )
        try:
            await manager.archive.async_stop()
        except Exception:
            _LOGGER.exception("Échec de l'arrêt de l'archive après son erreur de démarrage")
        manager.archive = None
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    # The manager retains a copy of OLD settings: settle before changing prices.
    await entry.runtime_data.async_flush()
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        archive = getattr(entry.runtime_data, "archive", None)
        try:
            if archive is not None:
                await archive.async_stop()
        finally:
            await entry.runtime_data.async_stop()
        return True
    return False


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    from .archive import async_remove_archive

    await async_remove_archive(hass, entry.entry_id)
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()

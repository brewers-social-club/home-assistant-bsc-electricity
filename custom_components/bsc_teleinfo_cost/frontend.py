"""Serve the bundled card and register it with Lovelace's resource loader."""

import asyncio
import logging
from pathlib import Path
from urllib.parse import urlsplit

from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import LOVELACE_DATA, MODE_STORAGE
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.core import HomeAssistant

from .const import DOMAIN, VERSION

CARD_URL = f"/{DOMAIN}/bsc-electricity-hourly-card.js"
_DATA_REGISTERED = f"{DOMAIN}_frontend_registered"
_DATA_LOCK = f"{DOMAIN}_frontend_lock"
_DATA_YAML_WARNING = f"{DOMAIN}_frontend_yaml_warning"
_LOGGER = logging.getLogger(__name__)


def _is_card_url(url: str) -> bool:
    """Own only our exact local path, regardless of cache/version parameters."""
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return not parsed.scheme and not parsed.netloc and parsed.path == CARD_URL


async def _async_register_resource(hass: HomeAssistant, module_url: str) -> bool:
    """Reconcile storage resources through HA's public collection methods."""
    lovelace = hass.data.get(LOVELACE_DATA)
    if lovelace is None:
        _LOGGER.warning(
            "Les ressources Lovelace ne sont pas disponibles ; chargement de secours de la carte BSC Électricité. Rechargez l'intégration après le démarrage du tableau de bord."
        )
        return False
    resources = lovelace.resources
    if lovelace.resource_mode != MODE_STORAGE:
        # YAML is user-owned. Do not append to its in-memory collection either:
        # that would disappear on resource reload and misrepresent persistence.
        configured = any(
            item.get("url") == module_url and item.get("type") == "module"
            for item in resources.async_items()
        )
        if not configured and hass.data.get(_DATA_YAML_WARNING) != module_url:
            _LOGGER.warning(
                "Les ressources Lovelace sont gérées en YAML. Pour charger durablement la carte BSC Électricité, ajoutez une ressource avec url: %s et type: module. Le YAML n'a pas été modifié ; le chargement de secours reste actif.",
                module_url,
            )
            hass.data[_DATA_YAML_WARNING] = module_url
        return False
    if not isinstance(resources, ResourceStorageCollection):
        raise TypeError("Collection de ressources Lovelace inattendue")
    # This public method ensures lazy storage is loaded *and* marks it loaded.
    # Creating before loading could replace a user's existing resource list.
    await resources.async_get_info()
    owned = [item for item in resources.async_items() if _is_card_url(item.get("url"))]
    if not owned:
        await resources.async_create_item({"url": module_url, "res_type": "module"})
        return True
    current = next(
        (item for item in owned if item.get("url") == module_url and item.get("type") == "module"),
        owned[0],
    )
    if current.get("url") != module_url or current.get("type") != "module":
        await resources.async_update_item(current["id"], {"url": module_url, "res_type": "module"})
    for item in owned:
        if item["id"] != current["id"]:
            await resources.async_delete_item(item["id"])
    return True


def _sync_fallback(hass: HomeAssistant, module_url: str, enabled: bool) -> None:
    """Prefer Lovelace loading; retain extra modules for YAML/error fallback."""
    urls = hass.data[frontend.DATA_EXTRA_MODULE_URL].urls
    for url in urls:
        if _is_card_url(url) and (not enabled or url != module_url):
            frontend.remove_extra_js_url(hass, url)
    if enabled and module_url not in hass.data[frontend.DATA_EXTRA_MODULE_URL].urls:
        frontend.add_extra_js_url(hass, module_url)


async def async_setup_frontend(hass: HomeAssistant) -> None:
    """Register the route once; repair/update resources on setup and reload."""
    lock = hass.data.setdefault(_DATA_LOCK, asyncio.Lock())
    async with lock:
        if not hass.data.get(_DATA_REGISTERED):
            try:
                await hass.http.async_register_static_paths(
                    [
                        StaticPathConfig(
                            CARD_URL,
                            str(Path(__file__).parent / "www" / "bsc-electricity-hourly-card.js"),
                            False,
                        )
                    ]
                )
            except Exception:
                _LOGGER.exception(
                    "Impossible de servir le module de la carte BSC Électricité ; rechargez l'intégration pour réessayer. Le suivi des coûts reste indépendant."
                )
                return
            hass.data[_DATA_REGISTERED] = True
        module_url = f"{CARD_URL}?v={VERSION}"
        try:
            registered = await _async_register_resource(hass, module_url)
        except Exception:
            # A damaged/unavailable dashboard resource store must not stop
            # electricity accounting. A later setup/reload retries the repair.
            _LOGGER.exception(
                "Impossible d'enregistrer la ressource Lovelace BSC Électricité ; chargement de secours actif. Le suivi des coûts reste indépendant."
            )
            registered = False
        _sync_fallback(hass, module_url, not registered)

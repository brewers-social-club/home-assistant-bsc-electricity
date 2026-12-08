"""Resource registration against Home Assistant's actual collection APIs."""

import asyncio
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.components import frontend
from homeassistant.components.lovelace import LovelaceData
from homeassistant.components.lovelace import resources as ha_resources
from homeassistant.components.lovelace.const import LOVELACE_DATA, MODE_STORAGE, MODE_YAML
from homeassistant.components.lovelace.resources import ResourceStorageCollection, ResourceYAMLCollection

from custom_components.bsc_teleinfo_cost import frontend as module
from custom_components.bsc_teleinfo_cost.const import VERSION

CARD_URL = module.CARD_URL
MODULE_URL = f"{CARD_URL}?v={VERSION}"


class ResourceStore:
    """Isolate disk I/O, retaining the real collection's save/load format."""

    def __init__(self, hass, data=None):
        self.hass = hass
        self.data = deepcopy(data)
        self.async_load = AsyncMock(side_effect=self.load)
        self.async_save = AsyncMock(side_effect=self.save)
        self.async_delay_save = Mock(side_effect=lambda factory, delay: self.save_now(factory()))

    async def load(self):
        await asyncio.sleep(0)
        return deepcopy(self.data)

    async def save(self, data):
        self.save_now(data)

    def save_now(self, data):
        self.data = deepcopy(data)


def make_hass(extra_urls=()):
    on_change = Mock()
    urls = frontend.UrlManager(on_change, list(extra_urls))
    instance = SimpleNamespace(
        data={frontend.DATA_EXTRA_MODULE_URL: urls},
        http=SimpleNamespace(async_register_static_paths=AsyncMock()),
    )
    return instance, urls, on_change


def storage_collection(hass, data=None):
    store = ResourceStore(hass, data)
    config = SimpleNamespace(async_load=AsyncMock(return_value={}), async_save=AsyncMock())
    with patch.object(ha_resources.storage, "Store", return_value=store):
        resources = ResourceStorageCollection(hass, config)
    hass.data[LOVELACE_DATA] = LovelaceData(
        resource_mode=MODE_STORAGE, dashboards={}, resources=resources, yaml_dashboards={},
    )
    return resources, store


def yaml_collection(hass, items):
    resources = ResourceYAMLCollection(items)
    hass.data[LOVELACE_DATA] = LovelaceData(
        resource_mode=MODE_YAML, dashboards={}, resources=resources, yaml_dashboards={},
    )
    return resources


class FrontendResourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_storage_registration_loads_then_persists_module_once(self):
        hass, urls, on_change = make_hass()
        resources, store = storage_collection(hass)
        await module.async_setup_frontend(hass)
        await module.async_setup_frontend(hass)

        hass.http.async_register_static_paths.assert_awaited_once()
        static_path = hass.http.async_register_static_paths.await_args.args[0][0]
        self.assertEqual(static_path.url_path, CARD_URL)
        self.assertTrue(Path(static_path.path).is_file())
        self.assertFalse(static_path.cache_headers)
        self.assertTrue(resources.loaded)
        store.async_load.assert_awaited_once()
        self.assertEqual(len(resources.async_items()), 1)
        self.assertEqual(resources.async_items()[0]["url"], MODULE_URL)
        self.assertEqual(resources.async_items()[0]["type"], "module")
        self.assertEqual(store.data, {"items": resources.async_items()})
        self.assertNotIn("res_type", store.data["items"][0])
        store.async_delay_save.assert_called_once()
        self.assertFalse(urls.urls)
        on_change.assert_not_called()

    async def test_stored_resource_survives_restart_without_duplicate_or_rewrite(self):
        first, _, _ = make_hass()
        original_resources, original_store = storage_collection(first)
        await module.async_setup_frontend(first)
        identifier = original_resources.async_items()[0]["id"]

        restarted, urls, _ = make_hass()
        resources, store = storage_collection(restarted, original_store.data)
        await module.async_setup_frontend(restarted)
        self.assertEqual(resources.async_items(), original_resources.async_items())
        self.assertEqual(resources.async_items()[0]["id"], identifier)
        store.async_load.assert_awaited_once()
        store.async_delay_save.assert_not_called()
        self.assertFalse(urls.urls)

    async def test_old_url_and_wrong_type_update_in_place(self):
        hass, _, _ = make_hass()
        resources, store = storage_collection(hass, {"items": [
            {"id": "old", "url": f"{CARD_URL}?v=0.3.0&cache=old#card", "type": "js"},
        ]})
        await module.async_setup_frontend(hass)
        self.assertEqual(resources.async_items(), [{"id": "old", "url": MODULE_URL, "type": "module"}])
        self.assertEqual(store.data["items"], resources.async_items())
        store.async_delay_save.assert_called_once()

    async def test_deduplicates_only_exact_owned_local_path(self):
        unrelated = [
            {"id": "external", "url": f"https://example.org{CARD_URL}?v=0", "type": "module"},
            {"id": "relative_external", "url": f"//example.org{CARD_URL}", "type": "module"},
            {"id": "other_local", "url": "/local/bsc-electricity-hourly-card.js", "type": "module"},
            {"id": "nested", "url": f"{CARD_URL}/other.js", "type": "module"},
            {"id": "malformed", "url": "https://[broken/path", "type": "module"},
        ]
        hass, _, _ = make_hass()
        resources, _ = storage_collection(hass, {"items": [
            {"id": "old", "url": f"{CARD_URL}?v=0.1", "type": "module"},
            {"id": "current", "url": MODULE_URL, "type": "module"},
            {"id": "duplicate", "url": CARD_URL, "type": "js"},
            *deepcopy(unrelated),
        ]})
        await module.async_setup_frontend(hass)
        self.assertEqual(resources.async_items(), [
            {"id": "current", "url": MODULE_URL, "type": "module"}, *unrelated,
        ])

    async def test_concurrent_setup_is_idempotent_and_reload_repairs_deletion(self):
        hass, _, _ = make_hass()
        resources, store = storage_collection(hass)
        await asyncio.gather(*(module.async_setup_frontend(hass) for _ in range(4)))
        self.assertEqual(len(resources.async_items()), 1)
        store.async_load.assert_awaited_once()
        store.async_delay_save.assert_called_once()
        await resources.async_delete_item(resources.async_items()[0]["id"])
        await module.async_setup_frontend(hass)
        self.assertEqual(len(resources.async_items()), 1)
        self.assertEqual(resources.async_items()[0]["url"], MODULE_URL)
        hass.http.async_register_static_paths.assert_awaited_once()

    async def test_success_removes_only_owned_extra_module_versions(self):
        other_url = "/local/another-card.js"
        remote_url = f"https://example.org{CARD_URL}"
        hass, urls, on_change = make_hass([MODULE_URL, CARD_URL, f"{CARD_URL}?v=0.3.0", other_url, remote_url])
        storage_collection(hass)
        # The previous integration version stored this string as its marker.
        hass.data[module._DATA_REGISTERED] = f"{CARD_URL}?v=0.3.0"
        await module.async_setup_frontend(hass)
        self.assertEqual(urls.urls, {other_url, remote_url})
        self.assertEqual(on_change.call_count, 3)
        hass.http.async_register_static_paths.assert_not_awaited()

    async def test_yaml_resources_remain_untouched_with_actionable_fallback(self):
        items = [{"url": "/local/another-card.js", "type": "module"}]
        hass, urls, on_change = make_hass([f"{CARD_URL}?v=0.3.0", "/local/other-extra.js"])
        resources = yaml_collection(hass, deepcopy(items))
        with self.assertLogs(module._LOGGER, level="WARNING") as logs:
            await module.async_setup_frontend(hass)
            await module.async_setup_frontend(hass)
        self.assertEqual(resources.async_items(), items)
        self.assertEqual(len(logs.output), 1)
        self.assertIn(MODULE_URL, logs.output[0])
        self.assertIn("type: module", logs.output[0])
        self.assertEqual(urls.urls, {MODULE_URL, "/local/other-extra.js"})
        self.assertEqual(on_change.call_count, 2)

    async def test_valid_yaml_entry_is_not_changed_or_warned_about(self):
        items = [{"url": MODULE_URL, "type": "module"}]
        hass, urls, _ = make_hass()
        resources = yaml_collection(hass, deepcopy(items))
        with patch.object(module._LOGGER, "warning") as warning:
            await module.async_setup_frontend(hass)
        self.assertEqual(resources.async_items(), items)
        warning.assert_not_called()
        self.assertEqual(urls.urls, {MODULE_URL})

    async def test_resource_load_failure_keeps_fallback_and_next_call_retries(self):
        hass, urls, _ = make_hass()
        resources, store = storage_collection(hass)
        store.async_load.side_effect = [RuntimeError("temporary resource-store failure"), {"items": []}]
        with self.assertLogs(module._LOGGER, level="ERROR"):
            await module.async_setup_frontend(hass)
        self.assertFalse(resources.loaded)
        self.assertEqual(urls.urls, {MODULE_URL})
        await module.async_setup_frontend(hass)
        self.assertTrue(resources.loaded)
        self.assertEqual(resources.async_items()[0]["url"], MODULE_URL)
        self.assertFalse(urls.urls)
        hass.http.async_register_static_paths.assert_awaited_once()

    async def test_static_route_failure_does_not_raise_and_is_retried(self):
        hass, _, _ = make_hass()
        resources, _ = storage_collection(hass)
        hass.http.async_register_static_paths.side_effect = [RuntimeError("HTTP not ready"), None]
        with self.assertLogs(module._LOGGER, level="ERROR"):
            await module.async_setup_frontend(hass)
        self.assertFalse(resources.loaded)
        self.assertFalse(hass.data.get(module._DATA_REGISTERED))
        await module.async_setup_frontend(hass)
        self.assertEqual(len(resources.async_items()), 1)
        self.assertEqual(hass.http.async_register_static_paths.await_count, 2)

    async def test_cancellation_is_not_swallowed_as_registration_failure(self):
        hass, urls, _ = make_hass()
        _, store = storage_collection(hass)
        store.async_load.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await module.async_setup_frontend(hass)
        self.assertFalse(urls.urls)

    async def test_real_home_assistant_http_serves_registered_module(self):
        from aiohttp.test_utils import TestClient, TestServer
        from homeassistant.components.http import HomeAssistantHTTP
        from homeassistant.components.http.cors import setup_cors

        hass, _, _ = make_hass()
        hass.async_add_executor_job = asyncio.to_thread
        hass.http = HomeAssistantHTTP(
            hass, ssl_certificate=None, ssl_peer_certificate=None, ssl_key=None,
            server_host=["127.0.0.1"], server_port=0, trusted_proxies=[],
            ssl_profile="modern",
        )
        setup_cors(hass.http.app, [])
        resources, _ = storage_collection(hass)
        await module.async_setup_frontend(hass)
        registered_url = resources.async_items()[0]["url"]
        async with TestClient(TestServer(hass.http.app)) as client:
            response = await client.get(registered_url)
            self.assertEqual(response.status, 200)
            self.assertIn(response.content_type, {"text/javascript", "application/javascript"})
            expected = (Path(module.__file__).parent / "www" / "bsc-electricity-hourly-card.js").read_bytes()
            self.assertEqual(await response.read(), expected)
            self.assertIn(b"bsc-electricity-hourly-card", expected)


if __name__ == "__main__":
    unittest.main()

"""Check the card's automatic resource loading with HA's actual URL manager."""

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from homeassistant.components import frontend

from custom_components.bsc_teleinfo_cost.const import VERSION
from custom_components.bsc_teleinfo_cost.frontend import (
    CARD_URL,
    async_setup_frontend,
)


class FrontendResourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_module_manager_loads_bundled_card_once(self):
        on_change = Mock()
        urls = frontend.UrlManager(on_change, [])
        hass = SimpleNamespace(
            data={frontend.DATA_EXTRA_MODULE_URL: urls},
            http=SimpleNamespace(async_register_static_paths=AsyncMock()),
        )
        await async_setup_frontend(hass)
        await async_setup_frontend(hass)

        hass.http.async_register_static_paths.assert_awaited_once()
        static_path = hass.http.async_register_static_paths.await_args.args[0][0]
        self.assertEqual(static_path.url_path, CARD_URL)
        self.assertTrue(Path(static_path.path).is_file())
        self.assertFalse(static_path.cache_headers)
        self.assertEqual(urls.urls, {f"{CARD_URL}?v={VERSION}"})
        on_change.assert_called_once_with("added", f"{CARD_URL}?v={VERSION}")


if __name__ == "__main__":
    unittest.main()

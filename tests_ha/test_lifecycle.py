"""Protect accounting and background-task cleanup when the archive fails."""

from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components import bsc_teleinfo_cost as integration


def setup_objects():
    hass = SimpleNamespace(config_entries=SimpleNamespace(
        async_forward_entry_setups=AsyncMock(),
        async_unload_platforms=AsyncMock(return_value=True),
    ))
    entry = SimpleNamespace(
        entry_id="test-entry",
        async_on_unload=MagicMock(),
        add_update_listener=MagicMock(return_value=lambda: None),
    )
    manager = SimpleNamespace(async_start=AsyncMock(), async_stop=AsyncMock())
    archive = SimpleNamespace(async_start=AsyncMock(), async_stop=AsyncMock())
    return hass, entry, manager, archive


class ArchiveLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_archive_starts_after_source_platforms_exist(self):
        hass, entry, manager, archive = setup_objects()

        async def start_archive():
            hass.config_entries.async_forward_entry_setups.assert_awaited_once()
            self.assertIs(entry.runtime_data, manager)

        archive.async_start.side_effect = start_archive
        with (
            patch.object(integration, "CostManager", return_value=manager),
            patch("custom_components.bsc_teleinfo_cost.archive.ArchiveManager", return_value=archive),
            patch("custom_components.bsc_teleinfo_cost.frontend.async_setup_frontend", new_callable=AsyncMock) as setup_frontend,
        ):
            self.assertTrue(await integration.async_setup_entry(hass, entry))
        setup_frontend.assert_awaited_once_with(hass)
        self.assertIs(manager.archive, archive)
        archive.async_start.assert_awaited_once()
        manager.async_stop.assert_not_awaited()

    async def test_failed_archive_does_not_disable_existing_accounting(self):
        hass, entry, manager, archive = setup_objects()
        archive.async_start.side_effect = ValueError("Invalid stored archive")
        with (
            patch.object(integration, "CostManager", return_value=manager),
            patch("custom_components.bsc_teleinfo_cost.archive.ArchiveManager", return_value=archive),
            patch("custom_components.bsc_teleinfo_cost.frontend.async_setup_frontend", new_callable=AsyncMock),
            self.assertLogs(integration.__name__, level="ERROR"),
        ):
            self.assertTrue(await integration.async_setup_entry(hass, entry))
        self.assertIsNone(manager.archive)
        archive.async_stop.assert_awaited_once()
        manager.async_stop.assert_not_awaited()
        entry.async_on_unload.assert_called_once()

    async def test_unsuccessful_platform_unload_keeps_collector_running(self):
        hass, entry, manager, archive = setup_objects()
        manager.archive = archive
        entry.runtime_data = manager
        hass.config_entries.async_unload_platforms.return_value = False
        self.assertFalse(await integration.async_unload_entry(hass, entry))
        archive.async_stop.assert_not_awaited()
        manager.async_stop.assert_not_awaited()

    async def test_archive_flush_failure_still_stops_accounting_listeners(self):
        hass, entry, manager, archive = setup_objects()
        manager.archive = archive
        entry.runtime_data = manager
        archive.async_stop.side_effect = OSError("Disk write failed")
        with self.assertRaises(OSError):
            await integration.async_unload_entry(hass, entry)
        manager.async_stop.assert_awaited_once()

    async def test_removal_cleans_archive_and_separate_ledger(self):
        hass, entry, _, _ = setup_objects()
        ledger_store = SimpleNamespace(async_remove=AsyncMock())
        with (
            patch("custom_components.bsc_teleinfo_cost.archive.async_remove_archive", new_callable=AsyncMock) as remove_archive,
            patch.object(integration, "Store", return_value=ledger_store),
        ):
            await integration.async_remove_entry(hass, entry)
        remove_archive.assert_awaited_once_with(hass, entry.entry_id)
        ledger_store.async_remove.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()

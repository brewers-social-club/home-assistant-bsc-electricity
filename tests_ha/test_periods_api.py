"""Archived views enforce current entity permissions before storage access."""

from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import probatio

from homeassistant.auth.permissions import OwnerPermissions, PermissionLookup, PolicyPermissions
from homeassistant.config_entries import ConfigEntryState

from custom_components.bsc_teleinfo_cost import hourly_api, periods_api as api
from custom_components.bsc_teleinfo_cost.const import DOMAIN

NOW = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
SOURCES = {key: f"sensor.{key}" for key in hourly_api.SOURCE_SUFFIXES}


def user(allowed=None):
    permissions = OwnerPermissions if allowed is None else PolicyPermissions(
        {"entities": {"entity_ids": {entity: {"read": True} for entity in allowed}}},
        PermissionLookup(None, None),
    )
    return SimpleNamespace(is_admin=False, permissions=permissions)


async def executor(function, *args):
    return function(*args)


def make_archive():
    return SimpleNamespace(
        known_source=MagicMock(return_value=False),
        async_register_sources=AsyncMock(return_value=[]),
        async_get_hours=AsyncMock(return_value=[]),
        schedule_current_if_due=MagicMock(),
        metadata=lambda: {"durable": True, "backfill_pending": True, "pending_days": 2, "latest_error": None},
    )


def make_entry(archive):
    return SimpleNamespace(entry_id="local", title="Local", state=ConfigEntryState.LOADED,
        runtime_data=SimpleNamespace(archive=archive, config={}, ledger=SimpleNamespace(ready=True)))


def energy_state(name="Fridge"):
    return SimpleNamespace(state="1", attributes={"friendly_name": name, "state_class": "total_increasing", "unit_of_measurement": "kWh"})


def make_hass(entry, states=None):
    return SimpleNamespace(
        data={}, config_entries=SimpleNamespace(async_entries=lambda domain: [entry]),
        states=SimpleNamespace(get=(states or {}).get),
        config=SimpleNamespace(components={"recorder"}),
        async_add_executor_job=AsyncMock(side_effect=executor),
    )


class PeriodsSchemaTests(unittest.TestCase):
    def test_real_schema_validates_scope_and_device_bounds(self):
        schema = api.ws_periods._ws_schema
        default = schema({"id": 1, "type": f"{DOMAIN}/periods", "date": "2026-12-08"})
        self.assertEqual(default["aggregation"], "hour")
        self.assertEqual(default["devices"], "energy")
        self.assertEqual(schema({**default, "aggregation": "month"})["aggregation"], "month")
        for field in ({"aggregation": "forever"}, {"devices": [{"entity": f"sensor.{index}"} for index in range(31)]}):
            with self.assertRaises(probatio.Invalid):
                schema({**default, **field})

    def test_registers_command_once(self):
        instance = SimpleNamespace(data={})
        with patch.object(api.websocket_api, "async_register_command") as register:
            api.async_setup(instance)
            api.async_setup(instance)
        register.assert_called_once_with(instance, api.ws_periods)


class PeriodsPermissionsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.archive = make_archive()
        self.entry = make_entry(self.archive)
        self.hass = make_hass(self.entry, {"sensor.fridge": energy_state(), "sensor.secret": energy_state("Private fridge")})
        self.source_patch = patch.object(hourly_api, "resolve_sources", return_value=SOURCES)
        self.source_patch.start()
        self.addCleanup(self.source_patch.stop)
        self.time_patch = patch.object(api.dt_util, "utcnow", return_value=NOW)
        self.time_patch.start()
        self.addCleanup(self.time_patch.stop)

    async def test_restricted_core_sources_stop_before_archive_or_preferences(self):
        with patch.object(api, "_native_devices", new_callable=AsyncMock) as native:
            with self.assertRaises(hourly_api.HourlyDataError) as raised:
                await api.async_build_response(self.hass, user([]), {"date": "2026-12-08", "aggregation": "month"})
        self.assertEqual(raised.exception.code, "not_found")
        self.archive.async_register_sources.assert_not_awaited()
        self.archive.async_get_hours.assert_not_awaited()
        native.assert_not_awaited()

    async def test_only_readable_devices_reach_archive_and_aggregation(self):
        allowed = [*SOURCES.values(), "sensor.fridge"]
        response = await api.async_build_response(self.hass, user(allowed), {
            "date": "2026-12-08", "aggregation": "day", "devices": [
                {"entity": "sensor.fridge", "included_in_stat": "sensor.secret"},
                {"entity": "sensor.secret", "name": "Private name"},
            ],
        })
        selected = self.archive.async_get_hours.await_args.args[2]
        self.assertEqual([device["id"] for device in selected], ["sensor.fridge"])
        self.assertIsNone(selected[0]["parent_id"])
        self.assertNotIn("Private name", str(response))
        self.assertNotIn("sensor.secret", str(response))
        self.assertEqual(len(response["buckets"]), 31)
        self.assertTrue(response["archive"]["backfill_pending"])
        self.hass.async_add_executor_job.assert_awaited_once()
        self.assertIs(self.hass.async_add_executor_job.await_args.args[0], api._project_and_aggregate)

    async def test_archived_device_remains_readable_during_current_outage(self):
        self.archive.known_source.return_value = True
        self.hass.states.get = lambda entity: None
        response = await api.async_build_response(self.hass, user(), {
            "date": "2026-12-08", "aggregation": "hour", "devices": [{"entity": "sensor.fridge"}],
        })
        self.assertTrue(response["devices"][0]["supported"])
        self.assertTrue(response["devices"][0]["archived_only"])
        self.assertNotIn("reason", response["devices"][0])
        self.assertFalse(any("capteur d'énergie cumulée" in warning for warning in response["warnings"]))

    async def test_native_device_selection_and_manual_selection_use_same_archive(self):
        with patch.object(api, "_native_devices", new=AsyncMock(return_value=([{"entity": "sensor.fridge", "name": "Native fridge"}], []))) as native:
            response = await api.async_build_response(self.hass, user(), {"date": "2026-12-08", "aggregation": "month"})
        native.assert_awaited_once()
        self.assertEqual(response["devices"][0]["name"], "Native fridge")
        self.archive.async_get_hours.assert_awaited_once()
        self.assertEqual(self.archive.async_get_hours.await_args.args[:2], ("2026-01-01", "2027-01-01"))
        self.archive.schedule_current_if_due.assert_called_once_with("2026-01-01", "2027-01-01")
        self.assertEqual(len(response["buckets"]), 12)

    async def test_archive_failure_is_actionable_and_does_not_read_history(self):
        self.entry.runtime_data.archive = None
        with self.assertRaises(hourly_api.HourlyDataError) as raised:
            await api.async_build_response(self.hass, user(), {"date": "2026-12-08"})
        self.assertEqual(raised.exception.code, "archive_unavailable")
        self.archive.async_get_hours.assert_not_awaited()

    async def test_invalid_calendar_date_is_rejected_before_entry_selection(self):
        with self.assertRaises(hourly_api.HourlyDataError) as raised:
            await api.async_build_response(self.hass, user(), {"date": "2026-02-30", "aggregation": "day"})
        self.assertEqual(raised.exception.code, "invalid_date")
        self.archive.async_register_sources.assert_not_awaited()

    async def test_read_permission_revocation_during_io_prevents_response(self):
        caller = user()
        async def revoke(*args):
            caller.permissions = user([]).permissions
            return []
        self.archive.async_get_hours.side_effect = revoke
        with self.assertRaises(hourly_api.HourlyDataError) as raised:
            await api.async_build_response(self.hass, caller, {"date": "2026-12-08", "devices": []})
        self.assertEqual(raised.exception.code, "unauthorized")


if __name__ == "__main__":
    unittest.main()

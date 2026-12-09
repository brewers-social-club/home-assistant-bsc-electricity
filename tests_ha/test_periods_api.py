"""Archived views enforce current entity permissions before storage access."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import probatio

from homeassistant.auth.permissions import OwnerPermissions, PermissionLookup, PolicyPermissions
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er

from custom_components.bsc_teleinfo_cost import hourly_api, periods_api as api
from custom_components.bsc_teleinfo_cost.const import DOMAIN

NOW = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
SOURCES = {key: f"sensor.{key}" for key in hourly_api.SOURCE_SUFFIXES}
FIXED_SOURCES = {
    "cout_abonnement_ttc": "sensor.fixed_cost",
    "abonnement_mensuel_ttc": "sensor.monthly_subscription",
}
TRACKING_START = datetime(2026, 11, 30, 23, tzinfo=timezone.utc)


def subscription_snapshot(start=TRACKING_START, stop=NOW, rate="31"):
    return {
        "version": 1,
        "true_start": start.isoformat(),
        "known_from": start.isoformat(),
        "recorded_until": stop.isoformat(),
        "time_zone": "Europe/Paris",
        "intervals": [{
            "start": start.isoformat(), "end": stop.isoformat(),
            "time_zone": "Europe/Paris", "monthly_htt": rate, "monthly_ttc": rate,
        }],
        "open_tail": {
            "start": stop.isoformat(), "time_zone": "Europe/Paris",
            "monthly_htt": rate, "monthly_ttc": rate,
        },
    }


class FixtureLedger:
    """Keep the production snapshot boundary, with independent JSON copies."""

    def __init__(self):
        self.ready = True
        self.data = subscription_snapshot()
        self.fixed_ttc = Decimal("10.123")
        self.cost_ttc = Decimal("4.567")
        self.subscription_snapshot = MagicMock(side_effect=lambda: deepcopy(self.data))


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
        runtime_data=SimpleNamespace(archive=archive, config={}, ledger=FixtureLedger()))


def energy_state(name="Fridge"):
    return SimpleNamespace(state="1", attributes={"friendly_name": name, "state_class": "total_increasing", "unit_of_measurement": "kWh"})


def make_hass(entry, states=None):
    return SimpleNamespace(
        data={}, config_entries=SimpleNamespace(async_entries=lambda domain: [entry]),
        states=SimpleNamespace(get=(states or {}).get),
        config=SimpleNamespace(components={"recorder"}),
        async_add_executor_job=AsyncMock(side_effect=executor),
    )


def recorded_hour(cost=1.0, device_cost=.4):
    start = datetime(2026, 12, 7, 23, 6, tzinfo=timezone.utc)
    return {
        "start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat(),
        "period": "HCH", "unit_price": .2, "status": "ok",
        "total_cost": cost, "total_energy_kwh": cost / .2,
        "devices": [{
            "id": "sensor.fridge", "name": "Fridge", "parent_id": None,
            "status": "ok", "energy_kwh": device_cost / .2, "cost": device_cost,
        }],
        "quality": {}, "issues": [],
        "unallocated_cost": cost - device_cost,
        "unallocated_energy_kwh": (cost - device_cost) / .2,
        "breakdown_status": "ok",
    }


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
        registry = SimpleNamespace(
            async_get_entity_id=lambda domain, platform, unique_id: FIXED_SOURCES.get(unique_id.removeprefix("local_"))
        )
        self.registry_patch = patch.object(er, "async_get", return_value=registry)
        self.registry_patch.start()
        self.addCleanup(self.registry_patch.stop)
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
        self.entry.runtime_data.ledger.subscription_snapshot.assert_not_called()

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

    async def test_subscription_is_separate_from_equipment_and_unallocated_consumption(self):
        self.archive.async_get_hours.return_value = [recorded_hour()]
        response = await api.async_build_response(self.hass, user(), {
            "date": "2026-12-08", "aggregation": "hour",
            "devices": [{"entity": "sensor.fridge"}],
        })
        hour = response["buckets"][0]
        self.assertAlmostEqual(hour["total_cost"], 1)
        self.assertAlmostEqual(hour["subscription_cost"], 31 / (31 * 24))
        self.assertAlmostEqual(hour["bill_cost"], 1 + 31 / (31 * 24))
        self.assertEqual(hour["subscription_status"], "ok")
        self.assertEqual(hour["bill_status"], "ok")
        self.assertAlmostEqual(hour["devices"][0]["cost"], .4)
        self.assertAlmostEqual(hour["unallocated_cost"], .6)
        self.assertAlmostEqual(response["summary"]["devices"][0]["cost"], .4)
        self.assertAlmostEqual(response["summary"]["unallocated_cost"], .6)
        self.entry.runtime_data.ledger.subscription_snapshot.assert_called_once()

    async def test_known_subscription_survives_completely_missing_consumption(self):
        response = await api.async_build_response(self.hass, user(), {
            "date": "2026-12-08", "aggregation": "hour", "devices": [],
        })
        hour = response["buckets"][0]
        self.assertIsNone(hour["total_cost"])
        self.assertIsNone(hour["unallocated_cost"])
        self.assertAlmostEqual(hour["subscription_cost"], 1 / 24)
        self.assertAlmostEqual(hour["bill_cost"], 1 / 24)
        self.assertEqual(hour["bill_status"], "partial")
        self.assertEqual(hour["subscription_status"], "ok")
        self.assertIsNone(response["summary"]["total_cost"])
        self.assertGreater(response["summary"]["subscription_cost"], 0)
        self.assertEqual(response["summary"]["bill_status"], "partial")

    async def test_closed_hour_boundary_limits_fixed_charges_in_every_view(self):
        expected = 12 / 24  # 00:06–12:06 Paris; now is 13:00 Paris.
        for aggregation in ("hour", "day", "month"):
            with self.subTest(aggregation=aggregation):
                self.entry.runtime_data.ledger.data = subscription_snapshot(
                    start=datetime(2026, 12, 7, 23, 6, tzinfo=timezone.utc)
                )
                response = await api.async_build_response(self.hass, user(), {
                    "date": "2026-12-08", "aggregation": aggregation, "devices": [],
                })
                self.assertAlmostEqual(response["summary"]["subscription_cost"], expected)
                self.assertAlmostEqual(response["summary"]["bill_cost"], expected)
                self.assertEqual(response["summary"]["bill_status"], "partial")
                if aggregation == "hour":
                    self.assertEqual(response["buckets"][-1]["end"], "2026-12-08T12:06:00+01:00")

    async def test_subscription_only_starts_at_its_own_tracking_timestamp(self):
        start = datetime(2026, 12, 7, 23, 36, tzinfo=timezone.utc)
        self.entry.runtime_data.ledger.data = subscription_snapshot(start=start)
        response = await api.async_build_response(self.hass, user(), {
            "date": "2026-12-08", "aggregation": "hour", "devices": [],
        })
        first = response["buckets"][0]
        self.assertAlmostEqual(first["subscription_cost"], .5 / 24)
        self.assertEqual(first["subscription_coverage"]["known_seconds"], 1800)
        self.assertEqual(first["subscription_coverage"]["not_tracked_seconds"], 1800)
        self.assertEqual(first["subscription_coverage"]["missing_seconds"], 0)

    async def test_historical_subscription_rate_change_is_not_repriced_from_current_config(self):
        start = datetime(2026, 12, 7, 23, 6, tzinfo=timezone.utc)
        change = start + timedelta(minutes=30)
        snapshot = subscription_snapshot(start=start, rate="62")
        snapshot["intervals"] = [
            {"start": start.isoformat(), "end": change.isoformat(), "time_zone": "Europe/Paris", "monthly_htt": "31", "monthly_ttc": "31"},
            {"start": change.isoformat(), "end": NOW.isoformat(), "time_zone": "Europe/Paris", "monthly_htt": "62", "monthly_ttc": "62"},
        ]
        self.entry.runtime_data.ledger.data = snapshot
        self.entry.runtime_data.config.update(subscription_supply="9999", subscription_distribution="9999")
        response = await api.async_build_response(self.hass, user(), {
            "date": "2026-12-08", "aggregation": "hour", "devices": [],
        })
        self.assertAlmostEqual(response["buckets"][0]["subscription_cost"], (31 + 62) / 2 / (31 * 24))
        self.assertEqual(response["buckets"][0]["subscription_status"], "ok")

    async def test_legacy_migration_does_not_invent_rates_before_known_history(self):
        known = datetime(2026, 12, 7, 23, 36, tzinfo=timezone.utc)
        snapshot = subscription_snapshot(start=known)
        snapshot["true_start"] = None
        self.entry.runtime_data.ledger.data = snapshot
        response = await api.async_build_response(self.hass, user(), {
            "date": "2026-12-08", "aggregation": "hour", "devices": [],
        })
        first = response["buckets"][0]
        self.assertAlmostEqual(first["subscription_cost"], .5 / 24)
        self.assertEqual(first["subscription_status"], "partial")
        self.assertEqual(first["subscription_coverage"]["missing_seconds"], 1800)
        self.assertEqual(first["subscription_coverage"]["not_tracked_seconds"], 0)
        self.assertEqual(first["bill_status"], "partial")

    async def test_restricted_fixed_sources_do_not_leak_amounts_or_history(self):
        self.archive.async_get_hours.return_value = [recorded_hour()]
        ledger = self.entry.runtime_data.ledger
        ledger.data = subscription_snapshot(
            start=datetime(2020, 3, 19, 17, 23, tzinfo=timezone.utc), rate="9876.54",
        )
        for omitted in FIXED_SOURCES.values():
            with self.subTest(omitted=omitted):
                allowed = [*SOURCES.values(), *(entity for entity in FIXED_SOURCES.values() if entity != omitted)]
                response = await api.async_build_response(self.hass, user(allowed), {
                    "date": "2026-12-08", "aggregation": "hour", "devices": [],
                })
                first = response["buckets"][0]
                self.assertIsNone(first["subscription_cost"])
                self.assertEqual(first["subscription_status"], "missing_data")
                self.assertEqual(first["bill_status"], "partial")
                self.assertAlmostEqual(first["total_cost"], 1)
                self.assertAlmostEqual(first["bill_cost"], 1)
                self.assertNotIn("9876.54", json.dumps(response))
                self.assertNotIn("2020-03-19T17:23", json.dumps(response))
                ledger.subscription_snapshot.assert_not_called()

    async def test_executor_receives_independent_subscription_snapshot(self):
        ledger = self.entry.runtime_data.ledger
        fixed_before, consumption_before = ledger.fixed_ttc, ledger.cost_ttc
        async def change_ledger_after_snapshot(function, *args):
            ledger.data["intervals"][0]["monthly_ttc"] = "9999"
            ledger.data["open_tail"]["monthly_ttc"] = "9999"
            return function(*args)
        self.hass.async_add_executor_job.side_effect = change_ledger_after_snapshot
        response = await api.async_build_response(self.hass, user(), {
            "date": "2026-12-08", "aggregation": "hour", "devices": [],
        })
        self.assertAlmostEqual(response["buckets"][0]["subscription_cost"], 1 / 24)
        self.assertEqual(ledger.fixed_ttc, fixed_before)
        self.assertEqual(ledger.cost_ttc, consumption_before)

    async def test_subscription_proration_preserves_dst_elapsed_hours_through_api(self):
        examples = (
            ("2026-03-29", datetime(2026, 3, 28, 23, 6, tzinfo=timezone.utc),
             datetime(2026, 3, 29, 22, 7, tzinfo=timezone.utc), "743", 23),
            ("2026-10-25", datetime(2026, 10, 24, 22, 6, tzinfo=timezone.utc),
             datetime(2026, 10, 25, 23, 7, tzinfo=timezone.utc), "745", 25),
        )
        for day, start, now, rate, count in examples:
            with self.subTest(day=day):
                self.entry.runtime_data.ledger.data = subscription_snapshot(start=start, stop=now, rate=rate)
                with patch.object(api.dt_util, "utcnow", return_value=now):
                    response = await api.async_build_response(self.hass, user(), {
                        "date": day, "aggregation": "hour", "devices": [],
                    })
                self.assertEqual(len(response["buckets"]), count)
                self.assertAlmostEqual(response["summary"]["subscription_cost"], count)
                self.assertEqual(response["summary"]["subscription_coverage"]["known_seconds"], count * 3600)
                self.assertTrue(all(abs(hour["subscription_cost"] - 1) < 1e-10 for hour in response["buckets"]))

    async def test_missing_fixed_entity_does_not_read_snapshot_or_hide_consumption(self):
        self.archive.async_get_hours.return_value = [recorded_hour()]
        with patch.object(api, "resolve_subscription_sources", return_value=[]):
            response = await api.async_build_response(self.hass, user(), {
                "date": "2026-12-08", "aggregation": "hour", "devices": [],
            })
        self.entry.runtime_data.ledger.subscription_snapshot.assert_not_called()
        self.assertFalse(response["subscription"]["available"])
        self.assertIsNone(response["summary"]["subscription_cost"])
        self.assertEqual(response["buckets"][0]["total_cost"], 1)
        self.assertEqual(response["buckets"][0]["bill_status"], "partial")

    async def test_fixed_permission_revoked_during_executor_prevents_sensitive_response(self):
        caller = user()
        async def revoke_fixed_only(function, *args):
            caller.permissions = user(list(SOURCES.values())).permissions
            return function(*args)
        self.hass.async_add_executor_job.side_effect = revoke_fixed_only
        with self.assertRaises(hourly_api.HourlyDataError) as raised:
            await api.async_build_response(self.hass, caller, {
                "date": "2026-12-08", "aggregation": "hour", "devices": [],
            })
        self.assertEqual(raised.exception.code, "unauthorized")
        self.entry.runtime_data.ledger.subscription_snapshot.assert_called_once()


if __name__ == "__main__":
    unittest.main()

"""Durable archive and real-observation allocation regressions."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.bsc_teleinfo_cost import archive as module
from custom_components.bsc_teleinfo_cost.hourly import day_bounds
from custom_components.bsc_teleinfo_cost.tariff_calendar import TariffCalendar

DAY = "2026-12-08"
START, END = day_bounds(DAY)
NOW = START + timedelta(hours=2, minutes=4)
SOURCES = {key: f"sensor.{key}" for key in ("total_cost", "total_energy", "price_hph", "price_hch", "price_hpb", "price_hcb")}


class MemoryStore:
    values = {}
    writes = []
    removed = []

    def __init__(self, hass, version, key):
        self.key = key

    async def async_load(self):
        return deepcopy(self.values.get(self.key))

    async def async_save(self, value):
        self.values[self.key] = deepcopy(value)
        self.writes.append(self.key)

    async def async_remove(self):
        self.values.pop(self.key, None)
        self.removed.append(self.key)


async def executor(function, *args):
    return function(*args)


def make_hass(states=None):
    return SimpleNamespace(
        states=SimpleNamespace(get=(states or {}).get),
        async_add_executor_job=AsyncMock(side_effect=executor),
        config=SimpleNamespace(components={"recorder"}), data={},
        bus=SimpleNamespace(async_listen_once=MagicMock(return_value=MagicMock())),
    )


def make_entry():
    return SimpleNamespace(entry_id="local", runtime_data=SimpleNamespace(
        config={}, ledger=SimpleNamespace(started_at=START.isoformat()),
    ))


def observation(at, value, unit):
    return {"at": at.timestamp(), "state": str(value), "unit": unit, "synthetic": False}


def row(cost=1, device_cost=.4, price=.2, status="ok"):
    return {
        "s": START.isoformat(), "e": (START + timedelta(hours=1)).isoformat(),
        "p": "HCH", "r": price,
        "g": [status, 5 if status == "ok" else None, cost if status == "ok" else None, [False, 0, 0, 30, 0]],
        "d": {"registry:fridge": [status, 2 if status == "ok" else None, device_cost if status == "ok" else None, [False, 0, 0, 30, 0]]},
        "i": [],
    }


class ArchivePureTests(unittest.TestCase):
    def test_merge_preserves_other_devices_and_historical_price(self):
        previous = row()
        new = row(2, 8, 4)
        new["d"]["registry:oven"] = ["ok", 3, 12, [False, 0, 0, 30, 0]]
        merged = module.merge_hour(previous, new, True)
        self.assertEqual(merged["r"], .2)
        self.assertEqual(merged["g"][2], 2)  # Actual measured monetary increment.
        self.assertEqual(merged["d"]["registry:fridge"][2], .4)
        self.assertEqual(merged["d"]["registry:oven"][2], .6)
        self.assertNotIn("registry:oven", previous["d"])
        sealed = module.merge_hour(previous, new, False)
        self.assertEqual(sealed["g"][2], 1)
        self.assertEqual(sealed["d"]["registry:fridge"][2], .4)
        self.assertIn("registry:oven", sealed["d"])

    def test_a_temporary_gap_cannot_erase_a_valid_cell(self):
        original = row()
        self.assertEqual(module.merge_hour(original, row(status="missing_data"), True), original)

    def test_tariff_pin_does_not_apply_to_new_future_hours(self):
        streams = {f"price_{period}": [observation(START - timedelta(hours=1), .9, "EUR/kWh")] for period in ("hph", "hch", "hpb", "hcb")}
        pinned = module.pinned_tariff_streams(streams, TariffCalendar.from_config({}), START, START + timedelta(hours=2), [row(price=.2)])
        prices = pinned["price"]
        self.assertEqual(prices[0]["state"], "0.2")
        self.assertEqual(prices[-1]["state"], "0.9")
        self.assertEqual(prices[-1]["at"], (START + timedelta(hours=1)).timestamp())

    def test_unpack_only_returns_selected_device_identities(self):
        stored = row()
        stored["d"]["registry:private"] = ["ok", 1, .2, [False, 0, 0, 30, 0]]
        result = module.unpack_hour(stored, {"registry:fridge": "sensor.renamed_fridge"})
        self.assertEqual([device["id"] for device in result["devices"]], ["sensor.renamed_fridge"])
        self.assertIsNone(result["devices"][0]["parent_id"])

    def test_tariff_day_before_0006_belongs_to_previous_day(self):
        self.assertEqual(module.tariff_date(START - timedelta(minutes=2)).isoformat(), "2026-12-07")


class ArchiveStorageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        MemoryStore.values, MemoryStore.writes, MemoryStore.removed = {}, [], []
        self.store_patch = patch.object(module, "Store", MemoryStore)
        self.store_patch.start()
        self.addCleanup(self.store_patch.stop)
        self.registered = {
            "sensor.fridge": SimpleNamespace(id="fridge", entity_id="sensor.fridge"),
            "sensor.oven": SimpleNamespace(id="oven", entity_id="sensor.oven"),
        }
        self.registry = SimpleNamespace(async_get=lambda key: self.registered.get(key) or next((value for value in self.registered.values() if value.id == key), None))
        self.registry_patch = patch.object(module.er, "async_get", return_value=self.registry)
        self.registry_patch.start()
        self.addCleanup(self.registry_patch.stop)
        self.hass, self.entry = make_hass(), make_entry()
        self.archive = module.ArchiveManager(self.hass, self.entry)

    async def test_native_and_manual_sources_form_persistent_union(self):
        await self.archive.async_register_sources([{"id": "sensor.fridge"}])
        await self.archive.async_register_sources([{"id": "sensor.oven"}])
        await self.archive.async_register_sources([{"id": "sensor.fridge", "name": "Another card"}])
        self.assertEqual(set(self.archive.sources), {"registry:fridge", "registry:oven"})
        restarted = module.ArchiveManager(self.hass, self.entry)
        with (
            patch.object(module, "_native_devices", new=AsyncMock(return_value=([], []))),
            patch.object(module, "async_track_time_interval", return_value=MagicMock()),
            patch.object(restarted, "schedule_backfill"),
        ):
            await restarted.async_start()
        self.assertEqual(restarted.sources, self.archive.sources)
        await restarted.async_stop()

    async def test_source_bound_does_not_evict_previously_tracked_devices(self):
        self.archive.sources = {f"entity:sensor.device_{index}": {"entity_id": f"sensor.device_{index}"} for index in range(module.MAX_TRACKED_SOURCES)}
        warnings = await self.archive.async_register_sources([{"id": "sensor.fridge"}])
        self.assertEqual(len(self.archive.sources), module.MAX_TRACKED_SOURCES)
        self.assertNotIn("registry:fridge", self.archive.sources)
        self.assertTrue(warnings)

    async def test_stable_registry_identity_survives_rename_without_mixing_replacement(self):
        await self.archive.async_register_sources([{"id": "sensor.fridge"}])
        self.registered["sensor.renamed_fridge"] = self.registered.pop("sensor.fridge")
        self.registered["sensor.renamed_fridge"].entity_id = "sensor.renamed_fridge"
        self.assertTrue(self.archive.known_source("sensor.renamed_fridge"))
        self.registered["sensor.fridge"] = SimpleNamespace(id="replacement", entity_id="sensor.fridge")
        self.assertFalse(self.archive.known_source("sensor.fridge"))
        self.assertEqual(self.archive._current_entity("registry:fridge", self.archive.sources["registry:fridge"]), "sensor.renamed_fridge")

    async def test_corrupt_manifest_is_not_overwritten_even_on_stop(self):
        key = module._key(self.entry.entry_id)
        MemoryStore.values[key] = {"schema": 999, "sources": {}}
        with self.assertRaises(ValueError):
            await self.archive.async_start()
        await self.archive.async_stop()
        self.assertEqual(MemoryStore.values[key], {"schema": 999, "sources": {}})
        self.assertFalse(MemoryStore.writes)

    async def test_corrupt_month_is_not_replaced_by_empty_history(self):
        key = f"{module._key(self.entry.entry_id)}.2026-12"
        MemoryStore.values[key] = {"schema": 1, "days": {DAY: {"broken": {}}}}
        with self.assertRaises(ValueError):
            await self.archive.async_get_hours(DAY, "2026-12-09", [])
        self.assertFalse(MemoryStore.writes)

    async def test_month_survives_restart_and_reads_without_recorder(self):
        key = f"{module._key(self.entry.entry_id)}.2026-12"
        MemoryStore.values[key] = {"schema": 1, "days": {DAY: {str(int(START.timestamp())): row()}}}
        result = await self.archive.async_get_hours(DAY, "2026-12-09", [{"id": "sensor.fridge"}])
        self.assertEqual(result[0]["total_cost"], 1)
        self.assertEqual(result[0]["devices"][0]["cost"], .4)
        self.assertEqual(self.hass.async_add_executor_job.await_args.args[0], module._unpack_selected)

    async def test_backfill_uses_recorder_retention_and_ledger_start(self):
        self.entry.runtime_data.ledger.started_at = (START - timedelta(days=2)).isoformat()
        with patch("homeassistant.components.recorder.get_instance", return_value=SimpleNamespace(keep_days=1000)):
            days = self.archive._backfill_dates(NOW)
        self.assertEqual(self.archive.backfill_limit_days, 366)
        self.assertEqual(days, ["2026-12-08", "2026-12-07", "2026-12-06"])
        self.entry.runtime_data.ledger.started_at = (START - timedelta(days=100)).isoformat()
        with patch("homeassistant.components.recorder.get_instance", return_value=SimpleNamespace(keep_days=2)):
            self.assertEqual(self.archive._backfill_dates(NOW), ["2026-12-08", "2026-12-07"])

    async def test_stop_is_safe_before_start_and_removal_only_deletes_own_months(self):
        await self.archive.async_stop()
        await self.archive.async_stop()
        key = module._key(self.entry.entry_id)
        MemoryStore.values[key] = {"months": ["2026-12", "../outside"]}
        MemoryStore.values[f"{key}.2026-12"] = {"schema": 1, "days": {}}
        MemoryStore.values["another_entry"] = {"keep": True}
        await module.async_remove_archive(self.hass, self.entry.entry_id)
        self.assertEqual(set(MemoryStore.removed), {key, f"{key}.2026-12"})
        self.assertIn("another_entry", MemoryStore.values)

    async def test_card_refresh_only_queues_current_day_once_per_minute(self):
        self.archive._started = True
        with patch.object(module.dt_util, "utcnow", return_value=NOW), patch.object(self.archive, "_enqueue") as enqueue:
            with patch.object(module, "monotonic", return_value=1000):
                self.archive.schedule_current_if_due("2026-01-01", "2027-01-01")
                self.archive.schedule_current_if_due("2026-12-01", "2027-01-01")
            with patch.object(module, "monotonic", return_value=1060):
                self.archive.schedule_current_if_due("2026-01-01", "2027-01-01")
                self.archive.schedule_current_if_due("2025-01-01", "2026-01-01")
            self.assertEqual(enqueue.call_count, 2)
            self.assertTrue(all(call.args == ([DAY],) for call in enqueue.call_args_list))
        self.archive._queued.add(DAY)
        with patch.object(module.dt_util, "utcnow", return_value=NOW), patch.object(self.archive, "_enqueue") as enqueue:
            self.archive.schedule_current_if_due("2026-01-01", "2027-01-01")
            enqueue.assert_not_called()

    async def test_genuine_unchanged_anchor_survives_next_raw_history_refresh(self):
        first_now, second_now = START + timedelta(minutes=65), START + timedelta(minutes=70)
        states = {}
        self.hass.states.get = states.get
        self.archive.sources = {"registry:fridge": {"entity_id": "sensor.fridge"}}
        def live(at, value, unit):
            return SimpleNamespace(state=str(value), attributes={"unit_of_measurement": unit}, last_updated=START, last_reported=at)
        def history_values(second=False):
            result = {SOURCES[key]: [observation(START - timedelta(hours=1), .2, "EUR/kWh")] for key in SOURCES if key.startswith("price_")}
            for entity, unit, value in ((SOURCES["total_cost"], "EUR", 2), (SOURCES["total_energy"], "kWh", 10), ("sensor.fridge", "kWh", 10)):
                result[entity] = [observation(START, 0, unit)]
                if second:
                    result[entity].append(observation(second_now, value, unit))
                states[entity] = live(second_now if second else first_now, value if second else 0, unit)
            return result
        with (
            patch.object(module, "resolve_sources", return_value=SOURCES),
            patch.object(module.dt_util, "utcnow", return_value=first_now),
            patch.object(module, "_read_history", new=AsyncMock(return_value=history_values())) as reader,
        ):
            await self.archive.async_refresh_day(DAY)
        self.assertFalse(reader.await_args.kwargs["include_live"])
        result = await self.archive.async_get_hours(DAY, "2026-12-09", [{"id": "sensor.fridge"}])
        self.assertEqual(result[0]["status"], "ok")
        self.assertEqual(result[0]["total_cost"], 0)
        with (
            patch.object(module, "resolve_sources", return_value=SOURCES),
            patch.object(module.dt_util, "utcnow", return_value=second_now),
            patch.object(module, "_read_history", new=AsyncMock(return_value=history_values(True))),
        ):
            await self.archive.async_refresh_day(DAY)
        result = await self.archive.async_get_hours(DAY, "2026-12-09", [{"id": "sensor.fridge"}])
        self.assertEqual(result[0]["total_cost"], 0)
        self.assertEqual(result[0]["devices"][0]["cost"], 0)
        self.assertTrue(any(sample["at"] == first_now.timestamp() for sample in self.archive.anchors["registry:fridge"]))
        persisted = MemoryStore.values[module._key(self.entry.entry_id)]
        self.assertEqual(persisted["anchors"], self.archive.anchors)
        self.assertTrue(any(call.args[0] is module._analyze_archive_day for call in self.hass.async_add_executor_job.await_args_list))

    async def test_weekly_meter_reading_retries_older_missing_days_once(self):
        previous = NOW - timedelta(days=7)
        self.archive._started = True
        self.entry.runtime_data.ledger.started_at = (previous - timedelta(days=1)).isoformat()
        self.archive.anchors["registry:fridge"] = [observation(previous, 10, "kWh")]
        state = SimpleNamespace(state="12", attributes={"unit_of_measurement": "kWh"}, last_reported=NOW, last_updated=NOW)
        self.hass.states.get = lambda entity: state
        with patch.object(self.archive, "_enqueue") as enqueue:
            self.archive._capture_anchors({"registry:fridge": "sensor.fridge"}, NOW)
            self.archive._capture_anchors({"registry:fridge": "sensor.fridge"}, NOW + timedelta(minutes=15))
        enqueue.assert_called_once()
        dates = enqueue.call_args.args[0]
        self.assertEqual(dates[0], "2026-12-08")
        self.assertEqual(dates[-1], "2026-12-01")
        self.assertEqual(len(dates), 8)
        self.assertEqual(self.archive.anchors["registry:fridge"][0]["at"], previous.timestamp())

    async def test_long_gap_retry_is_bounded_and_never_precedes_tracking_start(self):
        self.archive._started = True
        self.entry.runtime_data.ledger.started_at = (NOW - timedelta(days=10)).isoformat()
        with patch.object(self.archive, "_enqueue") as enqueue:
            self.archive._schedule_long_gap((NOW - timedelta(days=1000)).timestamp(), NOW)
        self.assertEqual(len(enqueue.call_args.args[0]), 11)
        self.entry.runtime_data.ledger.started_at = (NOW - timedelta(days=1000)).isoformat()
        with patch.object(self.archive, "_enqueue") as enqueue:
            self.archive._schedule_long_gap((NOW - timedelta(days=1000)).timestamp(), NOW)
        self.assertEqual(len(enqueue.call_args.args[0]), 366)


if __name__ == "__main__":
    unittest.main()

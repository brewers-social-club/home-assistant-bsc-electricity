"""Hourly websocket schema, permissions and Recorder adaptation regressions.

Uses real Home Assistant decorators and permission policies. Recorder I/O and
the entry list are isolated test doubles; no server or database is started.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import probatio

from homeassistant.auth.permissions import OwnerPermissions, PermissionLookup, PolicyPermissions
from homeassistant.config_entries import ConfigEntryState

from custom_components.bsc_teleinfo_cost import hourly_api as api
from custom_components.bsc_teleinfo_cost.const import DOMAIN


NOW = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
QUERY_START = datetime(2026, 12, 7, 22, 6, tzinfo=timezone.utc)


def user(allowed=None):
    permissions = OwnerPermissions if allowed is None else PolicyPermissions(
        {"entities": {"entity_ids": {entity_id: {"read": True} for entity_id in allowed}}},
        PermissionLookup(None, None),
    )
    return SimpleNamespace(is_admin=False, permissions=permissions)


def entry(entry_id="example", title="Local"):
    return SimpleNamespace(
        entry_id=entry_id,
        title=title,
        state=ConfigEntryState.LOADED,
        runtime_data=SimpleNamespace(
            config={"name": title}, ledger=SimpleNamespace(ready=True), period="HPH"
        ),
    )


def hass(entries=(), states=None):
    state_map = states or {}
    return SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=lambda domain: list(entries)),
        states=SimpleNamespace(get=state_map.get),
        config=SimpleNamespace(components={"recorder"}),
        data={},
    )


def energy_state(name="Fridge", unit="kWh", state_class="total_increasing"):
    return SimpleNamespace(
        state="123.4",
        attributes={"friendly_name": name, "unit_of_measurement": unit, "state_class": state_class},
    )


class HourlySchemaTests(unittest.TestCase):
    def test_real_websocket_schema_defaults_and_manual_devices(self):
        schema = api.ws_hourly._ws_schema
        message = schema({"id": 1, "type": f"{DOMAIN}/hourly", "date": "2026-12-08"})
        self.assertEqual(message["devices"], "energy")
        manual = schema({
            **message,
            "devices": [{"entity": "sensor.fridge", "name": "Fridge", "included_in_stat": "sensor.room"}],
        })
        self.assertEqual(manual["devices"][0]["included_in_stat"], "sensor.room")
        with self.assertRaises(probatio.Invalid):
            schema({**message, "devices": [{"entity": f"sensor.device_{i}"} for i in range(31)]})
        with self.assertRaises(probatio.Invalid):
            schema({**message, "date": "not-a-date"})

    def test_registers_once_with_real_decorated_command(self):
        instance = hass()
        with patch.object(api.websocket_api, "async_register_command") as register:
            api.async_setup(instance)
            api.async_setup(instance)
        register.assert_called_once_with(instance, api.ws_hourly)
        self.assertEqual(api.ws_hourly._ws_command, f"{DOMAIN}/hourly")

    def test_source_entities_are_resolved_by_unique_id_after_rename(self):
        registry = MagicMock()
        renamed = {suffix: f"sensor.renamed_{key}" for key, suffix in api.SOURCE_SUFFIXES.items()}
        registry.async_get_entity_id.side_effect = lambda domain, platform, unique: renamed[unique.removeprefix("example_")]
        with patch.object(api.er, "async_get", return_value=registry):
            sources = api.resolve_sources(hass(), entry())
        self.assertEqual(sources["total_cost"], "sensor.renamed_total_cost")
        registry.async_get_entity_id.assert_any_call("sensor", DOMAIN, "example_cout_consommation_ttc")
        registry.async_get_entity_id.assert_any_call("sensor", DOMAIN, "example_prix_hch_ttc")
        self.assertNotIn("period", sources)
        self.assertNotIn("price", sources)

    def test_synthetic_start_is_not_promoted_to_real_boundary_measurement(self):
        raw = {
            "sensor.energy": [
                SimpleNamespace(last_updated=QUERY_START, state="1", attributes={"unit_of_measurement": "kWh"}),
                SimpleNamespace(last_updated=QUERY_START + timedelta(seconds=12), state="1.1", attributes={"unit_of_measurement": "kWh"}),
            ],
            "sensor.compressed": [{"s": "20", "a": {"unit_of_measurement": "Wh"}, "lu": QUERY_START.timestamp() + 30}],
        }
        converted = api.convert_history(raw, QUERY_START)
        self.assertTrue(converted["sensor.energy"][0]["synthetic"])
        self.assertFalse(converted["sensor.energy"][1]["synthetic"])
        self.assertEqual(converted["sensor.energy"][1]["at"], QUERY_START.timestamp() + 12)
        self.assertEqual(converted["sensor.compressed"][0]["unit"], "Wh")
        self.assertFalse(converted["sensor.compressed"][0]["synthetic"])

    def test_device_policy_filters_restricted_and_non_energy_sources(self):
        instance = hass(states={
            "sensor.fridge": energy_state(),
            "sensor.private": energy_state("Private device"),
            "sensor.power": energy_state("Power", "W", "measurement"),
        })
        devices, sources, warnings = api.prepare_devices(
            instance,
            user(["sensor.fridge", "sensor.power"]),
            [
                {"entity": "sensor.fridge", "included_in_stat": "sensor.private"},
                {"entity": "sensor.private", "name": "Secret"},
                {"entity": "sensor.power"},
                {"entity": "external:energy", "name": "External meter"},
            ],
        )
        self.assertEqual(sources, ["sensor.fridge"])
        self.assertNotIn("sensor.private", {device["id"] for device in devices})
        self.assertNotIn("Secret", " ".join(warnings))
        self.assertIsNone(devices[0]["parent_id"])
        reasons = {device["id"]: device.get("reason") for device in devices}
        self.assertEqual(reasons["sensor.power"], "not_cumulative_energy")
        self.assertNotIn("external:energy", reasons)
        external, external_sources, _ = api.prepare_devices(instance, user(), [{"entity": "external:energy"}])
        self.assertEqual(external[0]["reason"], "external_statistics")
        self.assertFalse(external_sources)

    def test_incomplete_cached_ledger_is_not_a_valid_zero_consumption_sample(self):
        state = SimpleNamespace(
            last_updated=QUERY_START + timedelta(seconds=12),
            state="1.23", attributes={"unit_of_measurement": "EUR", "donnees_completes": False},
        )
        result = api.convert_history({"sensor.cost": [state]}, QUERY_START)
        self.assertEqual(result["sensor.cost"][0]["state"], "unavailable")

    def test_recorder_neighbors_preserve_original_timestamps_without_synthetic_start(self):
        instance = hass()
        end = QUERY_START + timedelta(hours=4)
        before = SimpleNamespace(last_updated=QUERY_START, state="1", attributes={"unit_of_measurement": "kWh"})
        after = SimpleNamespace(last_updated=end + timedelta(hours=2), state="2", attributes={"unit_of_measurement": "kWh"})
        with (
            patch.object(api.history, "get_significant_states", return_value={}) as primary,
            patch.object(api.history, "state_changes_during_period", side_effect=[
                {"sensor.energy": [before]}, {"sensor.energy": [after]},
            ]) as neighbors,
        ):
            raw = api._history_with_neighbors(instance, ["sensor.energy"], ["sensor.energy"], QUERY_START, end, NOW)
        primary.assert_called_once_with(instance, QUERY_START, end, ["sensor.energy"], None, True, False, False, False)
        self.assertEqual(neighbors.call_args_list[0].args[5:], (True, 1, False))
        self.assertEqual(neighbors.call_args_list[1].args[5:], (False, 1, False))
        values = api.convert_history(raw, QUERY_START)["sensor.energy"]
        self.assertFalse(values[0]["synthetic"])
        self.assertEqual(values[0]["at"], QUERY_START.timestamp())
        self.assertEqual(values[1]["at"], after.last_updated.timestamp())


class HourlyPermissionAndHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_unreadable_core_sources_never_reach_history_or_energy_preferences(self):
        instance = hass([entry()])
        sources = {key: f"sensor.{key}" for key in api.SOURCE_SUFFIXES}
        with (
            patch.object(api, "resolve_sources", return_value=sources),
            patch.object(api, "_native_devices", new_callable=AsyncMock) as devices,
            patch.object(api, "_read_history", new_callable=AsyncMock) as history,
        ):
            with self.assertRaises(api.HourlyDataError) as raised:
                await api.async_build_response(instance, user([]), {"date": "2026-12-08"})
        self.assertEqual(raised.exception.code, "not_found")
        devices.assert_not_awaited()
        history.assert_not_awaited()

    async def test_selection_only_lists_readable_loaded_entries(self):
        items = [entry("a", "A"), entry("b", "B"), entry("hidden", "Hidden")]
        instance = hass(items)
        def resolve(_hass, config_entry):
            return {key: f"sensor.{config_entry.entry_id}_{key}" for key in api.SOURCE_SUFFIXES}
        allowed = [f"sensor.{identifier}_{key}" for identifier in ["a", "b"] for key in api.SOURCE_SUFFIXES]
        with patch.object(api, "resolve_sources", side_effect=resolve):
            result = await api.async_build_response(instance, user(allowed), {"date": "2026-12-08"})
        self.assertTrue(result["selection_required"])
        self.assertEqual(result["entries"], [{"entry_id": "a", "name": "A"}, {"entry_id": "b", "name": "B"}])

    async def test_raw_history_keeps_attributes_and_does_not_use_statistics(self):
        instance = hass()
        recorder = SimpleNamespace(async_add_executor_job=AsyncMock(return_value={
            "sensor.energy": [SimpleNamespace(
                last_updated=QUERY_START + timedelta(seconds=20), state="20", attributes={"unit_of_measurement": "Wh"}
            )]
        }))
        with patch.object(api, "get_instance", return_value=recorder):
            result = await api._read_history(instance, ["sensor.energy"], QUERY_START, NOW, ["sensor.energy"], NOW)
        recorder.async_add_executor_job.assert_awaited_once_with(
            api._history_with_neighbors,
            instance, ["sensor.energy"], ["sensor.energy"], QUERY_START, NOW, NOW,
        )
        self.assertEqual(result["sensor.energy"][0]["at"], QUERY_START.timestamp() + 20)
        self.assertEqual(result["sensor.energy"][0]["unit"], "Wh")

    async def test_live_unchanged_report_retains_real_time_not_query_time(self):
        reported = NOW - timedelta(seconds=45)
        state = energy_state()
        state.last_updated = NOW - timedelta(hours=4)
        state.last_reported = reported
        instance = hass(states={"sensor.energy": state})
        recorder = SimpleNamespace(async_add_executor_job=AsyncMock(return_value={}))
        with patch.object(api, "get_instance", return_value=recorder):
            result = await api._read_history(instance, ["sensor.energy"], QUERY_START, NOW, ["sensor.energy"], NOW)
        self.assertEqual(result["sensor.energy"][0]["at"], reported.timestamp())
        self.assertNotEqual(result["sensor.energy"][0]["at"], NOW.timestamp())
        self.assertFalse(result["sensor.energy"][0]["synthetic"])

    async def test_native_devices_preserve_energy_names_and_hierarchy(self):
        instance = hass()
        instance.config.components.add("energy")
        manager = SimpleNamespace(data={"device_consumption": [{
            "stat_consumption": "sensor.fridge", "stat_rate": "sensor.fridge_power",
            "name": "Cellar fridge", "included_in_stat": "sensor.cellar",
        }]})
        with patch("homeassistant.components.energy.data.async_get_manager", new=AsyncMock(return_value=manager)):
            devices, warnings = await api._native_devices(instance)
        self.assertEqual(devices, [{"entity": "sensor.fridge", "name": "Cellar fridge", "included_in_stat": "sensor.cellar"}])
        self.assertFalse(warnings)

    async def test_authorized_cache_cannot_bypass_later_permission_revocation(self):
        instance = hass([entry()], {"sensor.fridge": energy_state()})
        sources = {key: f"sensor.{key}" for key in api.SOURCE_SUFFIXES}
        message = {"date": "2026-12-08", "devices": [{"entity": "sensor.fridge"}]}
        with (
            patch.object(api, "resolve_sources", return_value=sources),
            patch.object(api.dt_util, "utcnow", return_value=NOW),
            patch.object(api, "_read_history", new=AsyncMock(return_value={})) as history,
            patch.object(api, "analyze_day", return_value={"hours": [], "summary": {}, "warnings": []}) as analyze,
        ):
            response = await api.async_build_response(instance, user(), message)
            self.assertEqual(response["entry_id"], "example")
            self.assertEqual(response["tariff_source"], "configured_calendar")
            self.assertEqual(analyze.call_args.kwargs["allocation_method"], "dominant_overlap")
            self.assertEqual(analyze.call_args.kwargs["calendar_config"], instance.config_entries.async_entries(DOMAIN)[0].runtime_data.config)
            history.assert_awaited_once()
            queried = history.await_args.args[1]
            self.assertEqual(set(queried), set(sources.values()) | {"sensor.fridge"})
            with self.assertRaises(api.HourlyDataError):
                await api.async_build_response(instance, user([]), message)
            history.assert_awaited_once()

    async def test_invalid_calendar_stops_before_history_query(self):
        config_entry = entry()
        config_entry.runtime_data.config["high_season_start"] = "12-99"
        instance = hass([config_entry])
        sources = {key: f"sensor.{key}" for key in api.SOURCE_SUFFIXES}
        with (
            patch.object(api, "resolve_sources", return_value=sources),
            patch.object(api, "_read_history", new_callable=AsyncMock) as history,
        ):
            with self.assertRaises(api.HourlyDataError) as raised:
                await api.async_build_response(instance, user(), {"date": "2026-12-08", "devices": []})
        self.assertEqual(raised.exception.code, "invalid_calendar")
        history.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()

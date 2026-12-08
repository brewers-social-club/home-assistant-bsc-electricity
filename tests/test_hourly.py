"""Hourly allocation regressions using real elapsed time and explicit readings."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from zoneinfo import ZoneInfo


PACKAGE_PATH = Path(__file__).resolve().parents[1] / "custom_components/bsc_teleinfo_cost"
PACKAGE = "_bsc_hourly_tests"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(PACKAGE_PATH)]
sys.modules[PACKAGE] = package
PATH = PACKAGE_PATH / "hourly.py"
SPEC = importlib.util.spec_from_file_location(f"{PACKAGE}.hourly", PATH)
hourly = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = hourly
SPEC.loader.exec_module(hourly)

PARIS = ZoneInfo("Europe/Paris")
DAY = "2026-12-08"
START = datetime(2026, 12, 8, 0, 6, tzinfo=PARIS).timestamp()


def point(at, state, unit=None, synthetic=False):
    return {"at": at, "state": str(state), "unit": unit, "synthetic": synthetic}


def fixture(hours=1, energy=1, cost=0.2):
    streams = {
        "period": [point(START - 3600, "HCH", synthetic=True)],
        "price": [point(START - 3600, "0.2", "EUR/kWh", True)],
        "total_energy": [point(START, 100, "kWh"), point(START + hours * 3600, 100 + energy, "kWh")],
        "total_cost": [point(START, 10, "EUR"), point(START + hours * 3600, 10 + cost, "EUR")],
    }
    return streams


def analyze(streams, devices=None, hours=1, now=None, day=DAY):
    if now is None:
        now = datetime.fromtimestamp(START + hours * 3600, timezone.utc)
    return hourly.analyze_day(day, now, streams, devices or [])


def add_device(streams, entity, energy, hours=1):
    streams[f"device:{entity}"] = [
        point(START, 0, "kWh"),
        point(START + hours * 3600, energy, "kWh"),
    ]


class WindowTests(unittest.TestCase):
    def test_only_elapsed_windows_are_returned(self):
        self.assertEqual(hourly.hour_windows(DAY, datetime.fromtimestamp(START + 3599, timezone.utc)), [])
        self.assertEqual(len(hourly.hour_windows(DAY, datetime.fromtimestamp(START + 3600, timezone.utc))), 1)

    def test_spring_dst_has_23_real_hours(self):
        windows = hourly.hour_windows("2026-03-29", datetime(2026, 3, 31, tzinfo=timezone.utc))
        self.assertEqual(len(windows), 23)
        self.assertTrue(all(end.timestamp() - start.timestamp() == 3600 for start, end in windows))
        special = [(start.astimezone(PARIS), end.astimezone(PARIS)) for start, end in windows if start.astimezone(PARIS).hour == 1][0]
        self.assertEqual((special[0].hour, special[1].hour), (1, 3))

    def test_autumn_dst_preserves_both_repeated_hours(self):
        windows = hourly.hour_windows("2026-10-25", datetime(2026, 10, 27, tzinfo=timezone.utc))
        self.assertEqual(len(windows), 25)
        repeated = [start.astimezone(PARIS).isoformat() for start, _ in windows if start.astimezone(PARIS).hour == 2]
        self.assertEqual(repeated, ["2026-10-25T02:06:00+02:00", "2026-10-25T02:06:00+01:00"])

    def test_naive_now_and_noncanonical_date_are_rejected(self):
        with self.assertRaises(ValueError):
            hourly.hour_windows(DAY, datetime(2026, 12, 9))
        with self.assertRaises(ValueError):
            hourly.day_bounds("20261208")


class AllocationTests(unittest.TestCase):
    def test_majority_interval_is_whole_not_prorated(self):
        winner, stop, overlap = hourly.dominant_window(START - 600, START + 120)
        self.assertEqual((winner, stop, overlap), (START - 3600, START, 600))

    def test_equal_overlap_prefers_later_hour(self):
        self.assertEqual(hourly.dominant_window(START - 300, START + 300)[0], START)
        self.assertEqual(hourly.dominant_window(START, START + 7200)[0], START + 3600)

    def test_long_interval_chooses_latest_full_hour(self):
        self.assertEqual(hourly.dominant_window(START - 100, START + 3 * 3600 + 100)[0], START + 2 * 3600)

    def test_previous_day_winner_is_not_forced_into_requested_day(self):
        streams = fixture()
        streams["total_energy"] = [point(START - 600, 0, "kWh"), point(START + 120, 1, "kWh"), point(START + 3600, 2, "kWh")]
        streams["total_cost"] = [point(START - 600, 0, "EUR"), point(START + 120, 0.2, "EUR"), point(START + 3600, 0.4, "EUR")]
        result = analyze(streams)["hours"][0]
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["total_energy_kwh"], 1)
        self.assertEqual(result["total_cost"], 0.2)

    def test_unfinished_winner_is_not_moved_to_completed_hour(self):
        streams = fixture()
        streams["total_energy"] = [point(START, 0, "kWh"), point(START + 3500, 0, "kWh"), point(START + 3800, 1, "kWh")]
        streams["total_cost"] = [point(START, 0, "EUR"), point(START + 3500, 0, "EUR"), point(START + 3800, 0.2, "EUR")]
        result = analyze(streams, now=datetime.fromtimestamp(START + 3900, timezone.utc))
        self.assertEqual(len(result["hours"]), 1)
        self.assertEqual(result["hours"][0]["total_energy_kwh"], 0)
        self.assertEqual(result["hours"][0]["total_cost"], 0)

    def test_observed_deltas_are_conserved_without_interpolation(self):
        streams = fixture(hours=2)
        times = [START, START + 3500, START + 3700, START + 7200]
        streams["total_energy"] = [point(at, value, "kWh") for at, value in zip(times, [0, 1, 2, 3])]
        streams["total_cost"] = [point(at, value, "EUR") for at, value in zip(times, [0, 0.2, 0.4, 0.6])]
        result = analyze(streams, hours=2)
        self.assertEqual([hour["total_energy_kwh"] for hour in result["hours"]], [1, 2])
        self.assertEqual([hour["total_cost"] for hour in result["hours"]], [0.2, 0.4])
        self.assertEqual(result["summary"]["total_energy_kwh"], 3)
        self.assertTrue(result["hours"][1]["quality"]["approximate_time_allocation"])

    def test_synthetic_counter_snapshot_cannot_create_consumption(self):
        streams = fixture()
        streams["total_energy"][0]["synthetic"] = True
        result = analyze(streams)["hours"][0]
        self.assertEqual(result["status"], "missing_data")
        self.assertIsNone(result["total_energy_kwh"])


class DataQualityTests(unittest.TestCase):
    def test_missing_data_summary_is_not_a_zero_cost_day(self):
        result = analyze({})
        self.assertEqual(result["summary"]["displayed_hours"], 0)
        self.assertIsNone(result["summary"]["total_cost"])

    def test_counter_reset_inside_hour_is_a_gap(self):
        streams = fixture()
        streams["total_cost"] = [point(START, 10, "EUR"), point(START + 1800, 1, "EUR"), point(START + 3600, 10.2, "EUR")]
        result = analyze(streams)["hours"][0]
        self.assertEqual(result["status"], "counter_reset")
        self.assertIsNone(result["total_cost"])

    def test_unavailable_state_inside_hour_is_not_zero(self):
        streams = fixture()
        streams["total_energy"].insert(1, point(START + 1800, "unavailable", "kWh"))
        result = analyze(streams)["hours"][0]
        self.assertEqual(result["status"], "missing_data")
        self.assertIsNone(result["total_energy_kwh"])

    def test_energy_units_are_converted_and_power_units_rejected(self):
        streams = fixture()
        streams["total_energy"][-1] = point(START + 3600, 101000, "Wh")
        self.assertEqual(analyze(streams)["hours"][0]["total_energy_kwh"], 1)
        streams["total_energy"][-1]["unit"] = "W"
        self.assertEqual(analyze(streams)["hours"][0]["status"], "invalid_unit")

    def test_missing_tail_does_not_make_an_incomplete_reading_zero(self):
        streams = fixture()
        streams["total_energy"][-1]["at"] = START + 3500
        result = analyze(streams)["hours"][0]
        self.assertEqual(result["status"], "missing_data")
        self.assertIsNone(result["total_cost"])

    def test_price_revision_inside_hour_is_mixed_tariff(self):
        streams = fixture()
        streams["price"].append(point(START + 1800, 0.3, "EUR/kWh"))
        self.assertEqual(analyze(streams)["hours"][0]["status"], "mixed_tariff")

    def test_tariff_change_exactly_at_end_belongs_to_next_hour(self):
        streams = fixture()
        streams["price"].append(point(START + 3600, 0.3, "EUR/kWh"))
        streams["period"].append(point(START + 3600, "HPH"))
        self.assertEqual(analyze(streams)["hours"][0]["status"], "ok")

    def test_season_transition_at_midnight_is_not_a_single_tariff_hour(self):
        start = datetime(2026, 10, 31, 23, 6, tzinfo=PARIS).timestamp()
        end = start + 3600
        midnight = datetime(2026, 11, 1, tzinfo=PARIS).timestamp()
        streams = {
            "period": [point(start - 3600, "HPB"), point(midnight, "HPH")],
            "price": [point(start - 3600, 0.2, "EUR/kWh"), point(midnight, 0.3, "EUR/kWh")],
            "total_energy": [point(start, 0, "kWh"), point(end, 1, "kWh")],
            "total_cost": [point(start, 0, "EUR"), point(end, 0.21, "EUR")],
        }
        result = analyze(streams, now=datetime.fromtimestamp(end, timezone.utc), day="2026-10-31")
        self.assertEqual(result["hours"][-1]["status"], "mixed_tariff")


class EquipmentTests(unittest.TestCase):
    def test_nested_devices_are_counted_once(self):
        streams = fixture(energy=10, cost=2)
        devices = [
            {"id": "sensor.main", "name": "Main", "parent_id": None},
            {"id": "sensor.child", "name": "Child", "parent_id": "sensor.main"},
            {"id": "sensor.grandchild", "name": "Grandchild", "parent_id": "sensor.child"},
        ]
        for entity, energy in [("sensor.main", 10), ("sensor.child", 4), ("sensor.grandchild", 1)]:
            add_device(streams, entity, energy)
        result = analyze(streams, devices)["hours"][0]
        self.assertEqual([device["energy_kwh"] for device in result["devices"]], [6, 3, 1])
        self.assertEqual(result["unallocated_energy_kwh"], 0)
        self.assertEqual(result["unallocated_cost"], 0)

    def test_missing_child_suppresses_parent_exclusive_contribution(self):
        streams = fixture(energy=10, cost=2)
        devices = [{"id": "sensor.main"}, {"id": "sensor.child", "parent_id": "sensor.main"}]
        add_device(streams, "sensor.main", 10)
        result = analyze(streams, devices)["hours"][0]
        self.assertEqual(result["devices"][0]["status"], "missing_child")
        self.assertIsNone(result["devices"][0]["cost"])
        self.assertEqual(result["breakdown_status"], "incomplete")
        self.assertEqual(result["total_cost"], 2)

    def test_unselected_parent_does_not_hide_known_child(self):
        streams = fixture()
        add_device(streams, "sensor.child", 0.2)
        result = analyze(streams, [{"id": "sensor.child", "parent_id": "sensor.external"}])
        self.assertEqual(result["hours"][0]["devices"][0]["status"], "ok")
        self.assertTrue(result["warnings"])

    def test_negative_remainder_is_exposed_without_clamping(self):
        streams = fixture()
        add_device(streams, "sensor.device", 2)
        result = analyze(streams, [{"id": "sensor.device"}])["hours"][0]
        self.assertEqual(result["breakdown_status"], "inconsistent")
        self.assertEqual(result["unallocated_energy_kwh"], -1)
        self.assertEqual(result["unallocated_cost"], -0.2)

    def test_negative_parent_exclusive_is_exposed(self):
        streams = fixture(energy=10, cost=2)
        add_device(streams, "sensor.main", 1)
        add_device(streams, "sensor.child", 2)
        devices = [{"id": "sensor.main"}, {"id": "sensor.child", "parent_id": "sensor.main"}]
        result = analyze(streams, devices)["hours"][0]
        self.assertEqual(result["devices"][0]["status"], "inconsistent")
        self.assertEqual(result["devices"][0]["energy_kwh"], -1)
        self.assertEqual(result["breakdown_status"], "inconsistent")

    def test_cycle_is_flagged_instead_of_double_counted(self):
        streams = fixture()
        for entity in ["sensor.a", "sensor.b"]:
            add_device(streams, entity, 0.2)
        result = analyze(streams, [{"id": "sensor.a", "parent_id": "sensor.b"}, {"id": "sensor.b", "parent_id": "sensor.a"}])
        self.assertTrue(all(device["status"] == "invalid_hierarchy" for device in result["hours"][0]["devices"]))

    def test_measured_general_cost_is_not_repriced_to_device_allocation(self):
        streams = fixture(hours=2)
        times = [START, START + 3500, START + 3700, START + 7200]
        streams["total_energy"] = [point(at, value, "kWh") for at, value in zip(times, [0, 0, 1, 1])]
        streams["total_cost"] = [point(at, value, "EUR") for at, value in zip(times, [0, 0, 0.25, 0.25])]
        streams["device:sensor.device"] = list(streams["total_energy"])
        streams["period"].append(point(START + 3600, "HPH"))
        streams["price"].append(point(START + 3600, 0.3, "EUR/kWh"))
        result = analyze(streams, [{"id": "sensor.device"}], hours=2)["hours"][1]
        self.assertEqual(result["total_cost"], 0.25)
        self.assertEqual(result["devices"][0]["cost"], 0.3)
        self.assertEqual(result["unallocated_cost"], -0.05)
        self.assertGreater(result["quality"]["cross_tariff_intervals"], 0)


class ContractCalendarTests(unittest.TestCase):
    def calendar_streams(self, start, end):
        return {
            "period": [point(start - 3600, "HCH"), point(start + 20, "HPH")],
            "price": [point(start - 3600, 0.2, "EUR/kWh"), point(start + 20, 0.3, "EUR/kWh")],
            "price_hch": [point(start - 3600, 0.2, "EUR/kWh", True)],
            "price_hph": [point(start - 3600, 0.3, "EUR/kWh", True)],
            "price_hcb": [point(start - 3600, 0.1, "EUR/kWh", True)],
            "price_hpb": [point(start - 3600, 0.15, "EUR/kWh", True)],
            "total_energy": [point(start, 0, "kWh"), point(end, 1, "kWh")],
            "total_cost": [point(start, 0, "EUR"), point(end, 0.3, "EUR")],
        }

    def test_contract_calendar_ignores_delayed_live_tariff_report(self):
        start = START + 6 * 3600
        end = start + 3600
        result = hourly.analyze_day(DAY, datetime.fromtimestamp(end, timezone.utc), self.calendar_streams(start, end), [], calendar_config={})
        hour = result["hours"][-1]
        self.assertEqual(hour["status"], "ok")
        self.assertEqual(hour["period"], "HPH")
        self.assertEqual(hour["unit_price"], 0.3)

    def test_0556_to_0608_increment_belongs_wholly_to_0506_hch_hour(self):
        start = START + 5 * 3600
        end = start + 7200
        streams = self.calendar_streams(start, end)
        times = [start, start + 50 * 60, start + 62 * 60, end]
        streams["total_energy"] = [point(at, value, "kWh") for at, value in zip(times, [0, 0, 1, 1])]
        streams["total_cost"] = [point(at, value, "EUR") for at, value in zip(times, [0, 0, 0.2, 0.2])]
        streams["device:sensor.fridge"] = list(streams["total_energy"])
        result = hourly.analyze_day(DAY, datetime.fromtimestamp(end, timezone.utc), streams, [{"id": "sensor.fridge"}], calendar_config={})
        before, after = result["hours"][-2:]
        self.assertEqual((before["period"], after["period"]), ("HCH", "HPH"))
        self.assertEqual((before["total_energy_kwh"], after["total_energy_kwh"]), (1, 0))
        self.assertEqual(before["devices"][0]["cost"], 0.2)
        self.assertEqual(after["devices"][0]["cost"], 0)
        self.assertGreater(before["quality"]["allocated_cross_boundary_count"], 0)

    def test_contract_calendar_still_rejects_midnight_season_change(self):
        start = datetime(2026, 10, 31, 23, 6, tzinfo=PARIS).timestamp()
        end = start + 3600
        streams = self.calendar_streams(start, end)
        streams["period"] = [point(start - 3600, "HPH")]
        result = hourly.analyze_day("2026-10-31", datetime.fromtimestamp(end, timezone.utc), streams, [], calendar_config={})
        self.assertEqual(result["hours"][-1]["status"], "mixed_tariff")

    def test_actual_historical_period_price_revision_still_rejects_hour(self):
        start = START + 6 * 3600
        end = start + 3600
        streams = self.calendar_streams(start, end)
        streams["price_hph"].append(point(start + 1800, 0.31, "EUR/kWh"))
        result = hourly.analyze_day(DAY, datetime.fromtimestamp(end, timezone.utc), streams, [], calendar_config={})
        self.assertEqual(result["hours"][-1]["status"], "mixed_tariff")


if __name__ == "__main__":
    unittest.main()

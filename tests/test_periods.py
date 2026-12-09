"""Projection and calendar aggregation without repricing historical amounts."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from zoneinfo import ZoneInfo


PACKAGE_PATH = Path(__file__).resolve().parents[1] / "custom_components/bsc_teleinfo_cost"
PACKAGE = "_bsc_period_tests"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(PACKAGE_PATH)]
sys.modules[PACKAGE] = package
SPEC = importlib.util.spec_from_file_location(f"{PACKAGE}.periods", PACKAGE_PATH / "periods.py")
periods = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = periods
SPEC.loader.exec_module(periods)

PARIS = ZoneInfo("Europe/Paris")
UTC = timezone.utc
DAY = "2026-12-08"
START = datetime(2026, 12, 8, 0, 6, tzinfo=PARIS)
DEVICE = {"id": "sensor.fridge", "name": "Fridge", "parent_id": None}


def equipment(entity, energy, cost, status="ok"):
    return {"id": entity, "name": entity, "parent_id": None, "energy_kwh": energy, "cost": cost, "status": status, "quality": {}}


def hour(start, cost=0.2, energy=1, devices=None, period="HCH", status="ok"):
    start_utc = start.astimezone(UTC)
    return {
        "start": start_utc.astimezone(PARIS).isoformat(),
        "end": (start_utc + timedelta(hours=1)).astimezone(PARIS).isoformat(),
        "period": period,
        "unit_price": 99,  # Not a rate that any aggregator may use to reprice.
        "total_cost": cost if status == "ok" else None,
        "total_energy_kwh": energy if status == "ok" else None,
        "status": status,
        "devices": devices or [],
        "unallocated_cost": cost if status == "ok" else None,
        "unallocated_energy_kwh": energy if status == "ok" else None,
        "breakdown_status": "ok" if status == "ok" else "unavailable",
        "quality": {"max_gap_seconds": 30, "allocated_cross_boundary_count": 0},
        "issues": [],
    }


def day_hours(day, cost=0.2, energy=1):
    beginning, ending = periods.day_bounds(day)
    result = []
    while beginning < ending:
        result.append(hour(beginning, cost, energy))
        beginning += timedelta(hours=1)
    return result


def aggregate(aggregation, rows, devices=None, date=DAY, now=None):
    if now is None:
        now = datetime(2027, 1, 2, tzinfo=UTC)
    return periods.aggregate_hours(aggregation, date, now, rows, devices or [])


class ProjectionTests(unittest.TestCase):
    def test_nested_inclusive_meters_are_made_exclusive_once(self):
        selected = [
            {"id": "sensor.parent", "name": "Parent"},
            {"id": "sensor.child", "parent_id": "sensor.parent"},
            {"id": "sensor.grandchild", "parent_id": "sensor.child"},
        ]
        source = hour(START, cost=3, energy=10, devices=[
            equipment("sensor.parent", 10, 3), equipment("sensor.child", 4, 1.2), equipment("sensor.grandchild", 1, 0.4),
        ])
        projected = periods.project_hours([source], selected)[0]
        self.assertEqual([row["energy_kwh"] for row in projected["devices"]], [6, 3, 1])
        self.assertEqual([row["cost"] for row in projected["devices"]], [1.8, 0.8, 0.4])
        self.assertEqual(projected["unallocated_cost"], 0)

    def test_projection_replaces_collection_reconciliation(self):
        selected = [{"id": "sensor.parent"}, {"id": "sensor.child", "parent_id": "sensor.parent"}]
        source = hour(START, cost=2, energy=10, devices=[equipment("sensor.parent", 10, 2), equipment("sensor.child", 4, 0.8)])
        source["breakdown_status"] = "inconsistent"
        source["unallocated_cost"] = -0.8
        source["issues"] = [periods._RECONCILIATION_ISSUE]
        projected = periods.project_hours([source], selected)[0]
        self.assertEqual(projected["breakdown_status"], "ok")
        self.assertEqual(projected["unallocated_cost"], 0)
        self.assertEqual(projected["issues"], [])

    def test_unselected_parent_and_devices_do_not_leak_into_output(self):
        source = hour(START, devices=[equipment("sensor.fridge", 0.2, 0.04), equipment("sensor.private", 0.1, 0.02)])
        selected = [{**DEVICE, "parent_id": "sensor.private"}]
        projected = periods.project_hours([source], selected)[0]
        self.assertNotIn("sensor.private", str(projected))
        self.assertEqual(projected["devices"][0]["parent_id"], None)
        self.assertEqual(projected["unallocated_cost"], 0.16)

    def test_missing_child_is_not_subtracted_as_zero(self):
        source = hour(START, cost=2, energy=10, devices=[equipment("sensor.parent", 10, 2)])
        selected = [{"id": "sensor.parent"}, {"id": "sensor.child", "parent_id": "sensor.parent"}]
        projected = periods.project_hours([source], selected)[0]
        self.assertEqual(projected["devices"][0]["status"], "missing_child")
        self.assertIsNone(projected["devices"][0]["cost"])
        self.assertEqual(projected["unallocated_cost"], 2)
        self.assertEqual(projected["breakdown_status"], "incomplete")

    def test_negative_exclusive_evidence_is_not_added_to_known_subtotal(self):
        source = hour(START, cost=1, energy=5, devices=[equipment("sensor.parent", 1, 0.2), equipment("sensor.child", 2, 0.4)])
        selected = [{"id": "sensor.parent"}, {"id": "sensor.child", "parent_id": "sensor.parent"}]
        projected = periods.project_hours([source], selected)[0]
        self.assertEqual(projected["devices"][0]["status"], "inconsistent")
        self.assertEqual(projected["devices"][0]["cost"], -0.2)
        self.assertEqual(projected["unallocated_cost"], 0.6)
        self.assertEqual(projected["breakdown_status"], "inconsistent")

    def test_cycles_are_unavailable_instead_of_counted_twice(self):
        selected = [{"id": "sensor.a", "parent_id": "sensor.b"}, {"id": "sensor.b", "parent_id": "sensor.a"}]
        source = hour(START, devices=[equipment("sensor.a", 0.2, 0.04), equipment("sensor.b", 0.2, 0.04)])
        projected = periods.project_hours([source], selected)[0]
        self.assertTrue(all(row["status"] == "invalid_hierarchy" for row in projected["devices"]))
        self.assertEqual(projected["unallocated_cost"], 0.2)

    def test_sources_and_requested_devices_are_never_mutated(self):
        source = [hour(START, devices=[equipment("sensor.fridge", 0.2, 0.04)])]
        selected = [deepcopy(DEVICE)]
        before = deepcopy((source, selected))
        projected = periods.project_hours(source, selected)
        aggregate("hour", projected, selected, now=START + timedelta(hours=1))
        self.assertEqual((source, selected), before)


class AggregationTests(unittest.TestCase):
    def test_daily_sums_keep_historical_prices_and_exclusive_devices(self):
        source = [
            hour(START, cost=0.2, energy=1, devices=[equipment("sensor.fridge", 0.1, 0.02)], period="HCH"),
            hour(START + timedelta(hours=1), cost=0.6, energy=2, devices=[equipment("sensor.fridge", 0.5, 0.15)], period="HPH"),
        ]
        projected = periods.project_hours(source, [DEVICE])
        result = aggregate("day", projected, [DEVICE])
        day = result["buckets"][7]
        self.assertEqual(day["total_cost"], 0.8)
        self.assertEqual(day["total_energy_kwh"], 3)
        self.assertEqual(day["devices"][0]["cost"], 0.17)
        self.assertEqual(day["unallocated_cost"], 0.63)
        self.assertIsNone(day["period"])
        self.assertIsNone(day["unit_price"])
        self.assertEqual(day["tariff_totals"]["HPH"]["cost"], 0.6)
        self.assertEqual(day["status"], "partial")
        self.assertEqual(day["coverage"], {"expected_hours": 24, "completed_hours": 24, "counted_hours": 2, "missing_hours": 22, "pending_hours": 0})

    def test_monthly_view_has_twelve_bars_and_sums_different_month_rates(self):
        january = datetime(2026, 1, 1, 0, 6, tzinfo=PARIS)
        june = datetime(2026, 6, 1, 0, 6, tzinfo=PARIS)
        rows = [hour(january, cost=0.2), hour(june, cost=0.5)]
        result = aggregate("month", rows)
        self.assertEqual(len(result["buckets"]), 12)
        self.assertEqual(result["buckets"][0]["total_cost"], 0.2)
        self.assertEqual(result["buckets"][5]["total_cost"], 0.5)
        self.assertEqual(result["summary"]["total_cost"], 0.7)
        self.assertEqual(result["summary"]["coverage"]["expected_hours"], 365 * 24)

    def test_complete_day_with_zero_usage_is_zero_and_ok(self):
        result = aggregate("day", day_hours(DAY, cost=0, energy=0))
        day = result["buckets"][7]
        self.assertEqual(day["status"], "ok")
        self.assertEqual(day["total_cost"], 0)
        self.assertEqual(day["coverage"]["counted_hours"], 24)

    def test_missing_day_is_null_not_free(self):
        day = aggregate("day", [])["buckets"][7]
        self.assertEqual(day["status"], "missing_data")
        self.assertIsNone(day["total_cost"])
        self.assertEqual(day["coverage"]["missing_hours"], 24)

    def test_current_and_future_days_are_distinct(self):
        now = START + timedelta(hours=2, minutes=20)
        rows = [hour(START), hour(START + timedelta(hours=1))]
        result = aggregate("day", rows, now=now)
        current, future = result["buckets"][7:9]
        self.assertEqual(current["status"], "partial")
        self.assertTrue(current["in_progress"])
        self.assertFalse(current["is_closed"])
        self.assertEqual(current["coverage"], {"expected_hours": 24, "completed_hours": 2, "counted_hours": 2, "missing_hours": 0, "pending_hours": 22})
        self.assertEqual(future["status"], "future")
        self.assertIsNone(future["total_cost"])
        self.assertEqual(future["coverage"]["completed_hours"], 0)

    def test_hour_view_preserves_details_and_inserts_missing_slots(self):
        rows = [hour(START, devices=[equipment("sensor.fridge", 0.2, 0.04)])]
        projected = periods.project_hours(rows, [DEVICE])
        result = aggregate("hour", projected, [DEVICE], now=START + timedelta(hours=2, minutes=30))
        self.assertEqual(len(result["buckets"]), 2)
        self.assertEqual(result["buckets"][0]["period"], "HCH")
        self.assertEqual(result["buckets"][0]["unit_price"], 99)
        self.assertEqual(result["buckets"][0]["devices"][0]["coverage"]["counted_hours"], 1)
        self.assertEqual(result["buckets"][1]["status"], "missing_data")
        self.assertIsNone(result["buckets"][1]["total_cost"])

    def test_identical_duplicates_are_counted_once(self):
        one = hour(START)
        result = aggregate("hour", [one, deepcopy(one)], now=START + timedelta(hours=1))
        self.assertEqual(result["summary"]["total_cost"], 0.2)
        self.assertEqual(result["summary"]["coverage"]["counted_hours"], 1)

    def test_conflicting_duplicates_create_a_gap_and_warning(self):
        result = aggregate("hour", [hour(START), hour(START, cost=0.3)], now=START + timedelta(hours=1))
        self.assertEqual(result["buckets"][0]["status"], "conflicting_data")
        self.assertIsNone(result["summary"]["total_cost"])
        self.assertTrue(result["warnings"])

    def test_devices_use_same_general_hour_basis_and_keep_own_coverage(self):
        rows = [
            hour(START, devices=[equipment("sensor.fridge", 0.2, 0.04)]),
            hour(START + timedelta(hours=1), devices=[]),
            hour(START + timedelta(hours=2), status="missing_data", devices=[equipment("sensor.fridge", 20, 4)]),
        ]
        projected = periods.project_hours(rows, [DEVICE])
        result = aggregate("hour", projected, [DEVICE], now=START + timedelta(hours=3))
        summary = result["summary"]
        self.assertEqual(summary["total_cost"], 0.4)
        self.assertEqual(summary["devices"][0]["cost"], 0.04)
        self.assertEqual(summary["coverage"]["counted_hours"], 2)
        self.assertEqual(summary["devices"][0]["coverage"]["counted_hours"], 1)
        self.assertEqual(summary["devices"][0]["coverage"]["missing_hours"], 2)
        self.assertEqual(summary["breakdown_status"], "incomplete")

    def test_signed_remainders_cannot_cancel_inconsistency_flag(self):
        rows = [hour(START), hour(START + timedelta(hours=1))]
        rows[0]["unallocated_cost"] = -0.1
        rows[0]["breakdown_status"] = "inconsistent"
        rows[1]["unallocated_cost"] = 0.3
        result = aggregate("day", rows)["buckets"][7]
        self.assertEqual(result["unallocated_cost"], 0.2)
        self.assertEqual(result["breakdown_status"], "inconsistent")

    def test_inconsistent_signed_device_evidence_has_separate_known_subtotal(self):
        rows = [
            hour(START, devices=[equipment("sensor.fridge", -1, -0.2, "inconsistent")]),
            hour(START + timedelta(hours=1), devices=[equipment("sensor.fridge", 2, 0.4)]),
        ]
        result = aggregate("day", rows, [DEVICE])["summary"]["devices"][0]
        self.assertEqual(result["cost"], 0.2)
        self.assertEqual(result["known_cost"], 0.4)
        self.assertEqual(result["status"], "inconsistent")
        self.assertEqual(result["inconsistent_hours"], 1)
        self.assertEqual(result["coverage"]["counted_hours"], 1)

    def test_aggregation_does_not_subtract_hierarchy_again(self):
        selected = [{"id": "sensor.parent"}, {"id": "sensor.child", "parent_id": "sensor.parent"}]
        raw = hour(START, cost=2, energy=10, devices=[equipment("sensor.parent", 10, 2), equipment("sensor.child", 4, 0.8)])
        projected = periods.project_hours([raw], selected)
        result = aggregate("day", projected, selected)["summary"]
        self.assertEqual([row["cost"] for row in result["devices"]], [1.2, 0.8])
        self.assertEqual(result["unallocated_cost"], 0)


class CalendarTests(unittest.TestCase):
    def test_scope_dates_are_tariff_day_ranges(self):
        self.assertEqual(periods.scope_dates("hour", DAY), ("2026-12-08", "2026-12-09"))
        self.assertEqual(periods.scope_dates("day", "2026-02-12"), ("2026-02-01", "2026-03-01"))
        self.assertEqual(periods.scope_dates("month", DAY), ("2026-01-01", "2027-01-01"))

    def test_spring_day_has_23_hours_and_aggregates_them_all(self):
        result = aggregate("day", day_hours("2026-03-29"), date="2026-03-01")
        bucket = result["buckets"][28]
        self.assertEqual(bucket["coverage"]["expected_hours"], 23)
        self.assertEqual(bucket["coverage"]["counted_hours"], 23)
        self.assertEqual(bucket["status"], "ok")
        self.assertEqual(bucket["total_cost"], 4.6)
        self.assertEqual(result["summary"]["coverage"]["expected_hours"], 31 * 24 - 1)

    def test_autumn_day_has_25_distinct_hours(self):
        result = aggregate("day", day_hours("2026-10-25"), date="2026-10-01")
        bucket = result["buckets"][24]
        self.assertEqual(bucket["coverage"]["expected_hours"], 25)
        self.assertEqual(bucket["coverage"]["counted_hours"], 25)
        self.assertEqual(bucket["total_cost"], 5)
        self.assertEqual(result["summary"]["coverage"]["expected_hours"], 31 * 24 + 1)

    def test_last_tariff_hour_belongs_to_day_starting_it(self):
        last_hour = datetime(2026, 12, 8, 23, 6, tzinfo=PARIS)
        result = aggregate("day", [hour(last_hour)])
        self.assertEqual(result["buckets"][7]["total_cost"], 0.2)
        self.assertIsNone(result["buckets"][8]["total_cost"])

    def test_year_scope_respects_leap_year(self):
        result = aggregate("month", [], date="2028-12-08", now=datetime(2029, 1, 2, tzinfo=UTC))
        self.assertEqual(result["summary"]["coverage"]["expected_hours"], 366 * 24)
        self.assertEqual(result["buckets"][1]["coverage"]["expected_hours"], 29 * 24)

    def test_first_six_minutes_belong_to_previous_tariff_day(self):
        now = datetime(2026, 12, 8, 0, 4, tzinfo=PARIS)
        result = aggregate("day", [], now=now)
        self.assertEqual(result["buckets"][7]["status"], "future")
        self.assertTrue(result["buckets"][6]["in_progress"])

    def test_invalid_date_naive_time_and_unknown_aggregation_rejected(self):
        for aggregation, date, now in [
            ("invalid", DAY, START), ("hour", "20261208", START), ("hour", DAY, datetime(2026, 12, 8)),
        ]:
            with self.subTest(aggregation=aggregation, date=date, now=now):
                with self.assertRaises(ValueError):
                    aggregate(aggregation, [], date=date, now=now)


def fixed_snapshot(start, monthly="744", *, legacy=False):
    stamp = start.isoformat()
    return {
        "version": 1,
        "true_start": None if legacy else stamp,
        "known_from": stamp, "recorded_until": stamp,
        "time_zone": "Europe/Paris", "intervals": [],
        "open_tail": {
            "start": stamp, "time_zone": "Europe/Paris",
            "monthly_htt": monthly, "monthly_ttc": monthly,
        },
    }


class SubscriptionViewTests(unittest.TestCase):
    def test_bill_adds_fixed_fee_without_changing_equipment_or_remainder(self):
        now = START + timedelta(hours=1)
        source = hour(START, cost=2, energy=4, devices=[equipment(DEVICE["id"], 1, 0.5)])
        source["unallocated_cost"], source["unallocated_energy_kwh"] = 1.5, 3
        original = aggregate("hour", [source], [DEVICE], now=now)
        saved = deepcopy(original)
        snapshot = fixed_snapshot(START)
        saved_snapshot = deepcopy(snapshot)
        result = periods.add_subscription_costs(original, now, snapshot)
        bucket = result["buckets"][0]
        self.assertEqual(bucket["total_cost"], 2)
        self.assertEqual(bucket["subscription_cost"], 1)
        self.assertEqual(bucket["bill_cost"], 3)
        self.assertEqual(bucket["bill_status"], "ok")
        self.assertEqual(bucket["devices"][0]["cost"], 0.5)
        self.assertEqual(bucket["unallocated_cost"], 1.5)
        self.assertEqual(bucket["total_energy_kwh"], 4)
        self.assertEqual(original, saved)
        self.assertEqual(snapshot, saved_snapshot)

    def test_known_subscription_survives_missing_consumption_as_partial_subtotal(self):
        now = START + timedelta(days=1)
        result = periods.add_subscription_costs(aggregate("day", [], now=now), now, fixed_snapshot(START))
        day = result["buckets"][7]
        self.assertIsNone(day["total_cost"])
        self.assertIsNone(day["unallocated_cost"])
        self.assertEqual(day["subscription_cost"], 24)
        self.assertEqual(day["subscription_status"], "ok")
        self.assertEqual(day["bill_cost"], 24)
        self.assertEqual(day["bill_status"], "partial")

    def test_current_hour_and_future_days_are_not_charged(self):
        now = START + timedelta(hours=1, minutes=59)
        result = periods.add_subscription_costs(aggregate("day", [], now=now), now, fixed_snapshot(START))
        day, future = result["buckets"][7:9]
        self.assertEqual(day["subscription_cost"], 1)
        self.assertEqual(day["subscription_coverage"]["known_seconds"], 3600)
        self.assertEqual(result["subscription"]["counted_until"], (START + timedelta(hours=1)).isoformat())
        self.assertIsNone(future["subscription_cost"])
        self.assertIsNone(future["bill_cost"])
        self.assertEqual(future["bill_status"], "future")

    def test_before_real_tracking_is_not_a_zero_cost_bill(self):
        now = START + timedelta(hours=1)
        result = periods.add_subscription_costs(aggregate("day", [], now=now), now, fixed_snapshot(START))
        first = result["buckets"][0]
        self.assertIsNone(first["subscription_cost"])
        self.assertIsNone(first["bill_cost"])
        self.assertEqual(first["bill_status"], "not_tracked")
        self.assertEqual(first["subscription_coverage"]["not_tracked_seconds"], 86400)

    def test_legacy_period_keeps_known_consumption_without_inventing_fixed_history(self):
        now = START + timedelta(hours=2)
        analyzed = aggregate("hour", [hour(START), hour(START + timedelta(hours=1))], now=now)
        result = periods.add_subscription_costs(analyzed, now, fixed_snapshot(START + timedelta(hours=1), legacy=True))
        first, second = result["buckets"]
        self.assertIsNone(first["subscription_cost"])
        self.assertEqual(first["bill_cost"], 0.2)
        self.assertEqual(first["bill_status"], "partial")
        self.assertEqual(second["subscription_cost"], 1)
        self.assertEqual(second["bill_status"], "ok")
        self.assertFalse(result["subscription"]["history_complete"])
        self.assertIsNone(result["subscription"]["tracking_started_at"])
        self.assertTrue(any("ancien cumul" in message for message in result["warnings"]))

    def test_unavailable_subscription_does_not_expose_metadata_or_turn_into_zero(self):
        now = START + timedelta(hours=1)
        result = periods.add_subscription_costs(aggregate("hour", [hour(START)], now=now), now, None)
        bucket = result["buckets"][0]
        self.assertIsNone(bucket["subscription_cost"])
        self.assertEqual(bucket["subscription_status"], "missing_data")
        self.assertEqual(bucket["bill_cost"], 0.2)
        self.assertEqual(bucket["bill_status"], "partial")
        self.assertFalse(result["subscription"]["available"])
        self.assertIsNone(result["subscription"]["known_since"])
        self.assertIsNone(result["subscription"]["recorded_until"])

    def test_daily_and_monthly_subtotals_reconcile_with_hourly_values(self):
        now = START + timedelta(days=1)
        rows = day_hours(DAY)
        snapshot = fixed_snapshot(START)
        results = {
            aggregation: periods.add_subscription_costs(aggregate(aggregation, rows, now=now), now, snapshot)
            for aggregation in ("hour", "day", "month")
        }
        for result in results.values():
            self.assertAlmostEqual(result["summary"]["subscription_cost"], 24)
            self.assertAlmostEqual(result["summary"]["bill_cost"], 28.8)
            self.assertAlmostEqual(sum(bucket["bill_cost"] or 0 for bucket in result["buckets"]), 28.8)

    def test_dst_days_count_23_or_25_real_hours(self):
        for day, expected, monthly in [("2026-03-29", 23, "743"), ("2026-10-25", 25, "745")]:
            with self.subTest(day=day):
                start, end = periods.day_bounds(day)
                analyzed = aggregate("hour", day_hours(day), date=day, now=end)
                result = periods.add_subscription_costs(analyzed, end, fixed_snapshot(start, monthly))
                self.assertEqual(len(result["buckets"]), expected)
                self.assertEqual(result["summary"]["subscription_cost"], expected)
                self.assertEqual(result["summary"]["subscription_coverage"]["known_seconds"], expected * 3600)

    def test_first_six_minutes_keep_the_previous_completed_hour_cutoff(self):
        now = datetime(2026, 12, 9, 0, 4, tzinfo=PARIS)
        result = periods.add_subscription_costs(aggregate("day", [], now=now), now, fixed_snapshot(START))
        self.assertEqual(result["buckets"][7]["subscription_cost"], 23)
        self.assertEqual(result["buckets"][8]["subscription_status"], "future")

    def test_zero_rate_is_a_real_zero_fixed_component(self):
        now = START + timedelta(hours=1)
        result = periods.add_subscription_costs(aggregate("hour", [hour(START, cost=0, energy=0)], now=now), now, fixed_snapshot(START, "0"))
        bucket = result["buckets"][0]
        self.assertEqual(bucket["subscription_cost"], 0)
        self.assertEqual(bucket["bill_cost"], 0)
        self.assertEqual(bucket["bill_status"], "ok")

    def test_future_scope_has_no_counted_until_timestamp(self):
        now = START - timedelta(days=1)
        result = periods.add_subscription_costs(aggregate("hour", [], now=now), now, fixed_snapshot(START))
        self.assertIsNone(result["subscription"]["counted_until"])
        self.assertIsNone(result["summary"]["bill_cost"])
        self.assertEqual(result["summary"]["bill_status"], "future")

    def test_unrepresentable_combined_total_cannot_be_marked_complete(self):
        now = START + timedelta(hours=1)
        analyzed = aggregate("hour", [hour(START, cost=1e308)], now=now)
        result = periods.add_subscription_costs(analyzed, now, fixed_snapshot(START, "7.44e310"))
        bucket = result["buckets"][0]
        self.assertEqual(bucket["subscription_cost"], 1e308)
        self.assertIsNone(bucket["bill_cost"])
        self.assertEqual(bucket["bill_status"], "missing_data")


if __name__ == "__main__":
    unittest.main()

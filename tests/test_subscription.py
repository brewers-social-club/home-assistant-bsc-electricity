"""Historical fixed-charge proration independent of Home Assistant."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib.util
from pathlib import Path
import sys
import unittest
from zoneinfo import ZoneInfo

PATH = Path(__file__).resolve().parents[1] / "custom_components" / "bsc_teleinfo_cost" / "subscription.py"
SPEC = importlib.util.spec_from_file_location("_bsc_subscription_tests", PATH)
assert SPEC is not None and SPEC.loader is not None
subscription = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = subscription
SPEC.loader.exec_module(subscription)

calculate = subscription.calculate_subscription
restore = subscription.restore_history
D = Decimal
PARIS = ZoneInfo("Europe/Paris")
UTC = timezone.utc
START = datetime(2026, 12, 8, 0, 6, tzinfo=PARIS)


def interval(start, end, rate="744", zone="Europe/Paris"):
    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "monthly_htt": rate, "monthly_ttc": rate, "time_zone": zone,
    }


def history(start=START, end=None, rate="744", *, known_start=True, tail=False, zone="Europe/Paris"):
    end = end or start + timedelta(hours=1)
    return {
        "version": 1,
        "true_start": start.isoformat() if known_start else None,
        "known_from": start.isoformat(),
        "recorded_until": end.isoformat(),
        "time_zone": zone,
        "intervals": [interval(start, end, rate, zone)] if end > start else [],
        "open_tail": {
            "start": end.isoformat(), "monthly_htt": rate,
            "monthly_ttc": rate, "time_zone": zone,
        } if tail else None,
    }


class ProrationTests(unittest.TestCase):
    def test_complete_shifted_hour_uses_fraction_of_real_calendar_month(self):
        end = START + timedelta(hours=1)
        result = calculate(history(rate="32.2554"), START, end, end)
        self.assertEqual(result["subscription_status"], "ok")
        self.assertAlmostEqual(result["subscription_cost"], 32.2554 / 744, places=14)
        self.assertEqual(result["subscription_coverage"], {
            "expected_seconds": 3600, "known_seconds": 3600,
            "missing_seconds": 0, "not_tracked_seconds": 0,
        })

    def test_zero_rate_is_measured_zero_and_does_not_become_missing(self):
        end = START + timedelta(hours=1)
        result = calculate(history(rate="0"), START, end, end)
        self.assertEqual(result["subscription_cost"], 0)
        self.assertEqual(result["subscription_status"], "ok")

    def test_unrepresentable_amount_is_unavailable_instead_of_json_infinity(self):
        end = START + timedelta(hours=1)
        result = calculate(history(rate="1e400"), START, end, end)
        self.assertIsNone(result["subscription_cost"])
        self.assertEqual(result["subscription_status"], "missing_data")
        self.assertEqual(result["subscription_coverage"]["known_seconds"], 0)
        self.assertEqual(result["subscription_coverage"]["missing_seconds"], 3600)
        yearly_end = START + timedelta(days=366)
        extreme = calculate(history(START, yearly_end, rate="1e999999"), START, yearly_end, yearly_end)
        self.assertIsNone(extreme["subscription_cost"])
        self.assertEqual(extreme["subscription_status"], "missing_data")

    def test_untracked_hours_do_not_become_zero_cost_history(self):
        result = calculate(history(), START - timedelta(hours=1), START, START)
        self.assertIsNone(result["subscription_cost"])
        self.assertEqual(result["subscription_status"], "not_tracked")
        self.assertEqual(result["subscription_coverage"]["not_tracked_seconds"], 3600)
        self.assertEqual(result["subscription_coverage"]["missing_seconds"], 0)

    def test_first_partial_hour_charges_only_time_after_actual_subscription_start(self):
        actual_start = START + timedelta(minutes=15)
        end = START + timedelta(hours=1)
        result = calculate(history(actual_start, end), START, end, end)
        self.assertEqual(result["subscription_cost"], 0.75)
        self.assertEqual(result["subscription_status"], "partial")
        self.assertEqual(result["subscription_coverage"], {
            "expected_seconds": 3600, "known_seconds": 2700,
            "missing_seconds": 0, "not_tracked_seconds": 900,
        })

    def test_legacy_history_before_the_migration_anchor_stays_unknown(self):
        start = START + timedelta(hours=1)
        result = calculate(history(start, known_start=False), START, start, start)
        self.assertIsNone(result["subscription_cost"])
        self.assertEqual(result["subscription_status"], "missing_data")
        self.assertEqual(result["subscription_coverage"]["missing_seconds"], 3600)
        self.assertEqual(result["subscription_coverage"]["not_tracked_seconds"], 0)

    def test_legacy_partial_hour_exposes_known_subtotal_without_filling_earlier_time(self):
        anchor = START + timedelta(minutes=30)
        end = START + timedelta(hours=1)
        result = calculate(history(anchor, end, known_start=False), START, end, end)
        self.assertEqual(result["subscription_cost"], 0.5)
        self.assertEqual(result["subscription_status"], "partial")
        self.assertEqual(result["subscription_coverage"]["missing_seconds"], 1800)

    def test_open_tail_covers_seconds_after_last_tick_without_mutating_snapshot(self):
        end = START + timedelta(hours=1)
        recorded = end - timedelta(seconds=7)
        snapshot = history(START, recorded, tail=True)
        saved = deepcopy(snapshot)
        result = calculate(snapshot, START, end, end + timedelta(seconds=1))
        self.assertEqual(result["subscription_status"], "ok")
        self.assertEqual(result["subscription_cost"], 1)
        self.assertEqual(result["subscription_coverage"]["known_seconds"], 3600)
        self.assertEqual(snapshot, saved)

    def test_open_tail_never_charges_future_time(self):
        snapshot = history(START, START, tail=True)
        result = calculate(snapshot, START, START + timedelta(hours=2), START + timedelta(hours=1))
        self.assertEqual(result["subscription_cost"], 1)
        self.assertEqual(result["subscription_coverage"]["expected_seconds"], 3600)
        future = calculate(snapshot, START + timedelta(hours=1), START + timedelta(hours=2), START)
        self.assertIsNone(future["subscription_cost"])
        self.assertEqual(future["subscription_status"], "future")
        self.assertEqual(future["subscription_coverage"]["expected_seconds"], 0)

    def test_missing_permission_snapshot_exposes_unknown_time_without_amount(self):
        result = calculate(None, START, START + timedelta(hours=1), START + timedelta(hours=2))
        self.assertIsNone(result["subscription_cost"])
        self.assertEqual(result["subscription_status"], "missing_data")
        self.assertEqual(result["subscription_coverage"]["missing_seconds"], 3600)

    def test_snapshot_without_tail_does_not_invent_rates_after_last_known_accrual(self):
        recorded = START + timedelta(minutes=30)
        end = START + timedelta(hours=1)
        result = calculate(history(START, recorded), START, end, end)
        self.assertEqual(result["subscription_cost"], 0.5)
        self.assertEqual(result["subscription_status"], "partial")
        self.assertEqual(result["subscription_coverage"]["missing_seconds"], 1800)

    def test_historical_rate_change_inside_an_hour_is_prorated_at_its_effective_time(self):
        change = START + timedelta(minutes=30)
        end = START + timedelta(hours=1)
        snapshot = history(START, end)
        snapshot["intervals"] = [interval(START, change), interval(change, end, "1488")]
        # A current future rate must have no effect on a completed old interval.
        snapshot["open_tail"] = {"start": end.isoformat(), "monthly_htt": "2232", "monthly_ttc": "2232", "time_zone": "Europe/Paris"}
        result = calculate(snapshot, START, end, end + timedelta(hours=1))
        self.assertEqual(result["subscription_cost"], 1.5)
        self.assertEqual(result["subscription_status"], "ok")

    def test_microsecond_rate_boundaries_do_not_create_false_missing_coverage(self):
        end = START + timedelta(hours=1)
        times = [START, START + timedelta(seconds=121, microseconds=678911),
                 START + timedelta(seconds=2387, microseconds=991123), end]
        snapshot = history(START, end)
        snapshot["intervals"] = [
            interval(times[index], times[index + 1], str(744 + index))
            for index in range(len(times) - 1)
        ]
        result = calculate(snapshot, START, end, end)
        self.assertEqual(result["subscription_status"], "ok")
        self.assertEqual(result["subscription_coverage"]["known_seconds"], 3600)
        self.assertEqual(result["subscription_coverage"]["missing_seconds"], 0)

    def test_hour_crossing_a_month_boundary_uses_each_month_duration(self):
        start = datetime(2026, 2, 28, 23, 6, tzinfo=PARIS)
        end = datetime(2026, 3, 1, 0, 6, tzinfo=PARIS)
        result = calculate(history(start, end, "32.2554"), start, end, end)
        expected = 32.2554 * (0.9 / 672 + 0.1 / 743)
        self.assertAlmostEqual(result["subscription_cost"], expected, places=14)

    def test_dst_days_follow_23_and_25_actual_hours(self):
        for month, day, hours, month_hours in [(3, 29, 23, 743), (10, 25, 25, 745)]:
            with self.subTest(month=month):
                start = datetime(2026, month, day, 0, 6, tzinfo=PARIS)
                end = datetime(2026, month, day + 1, 0, 6, tzinfo=PARIS)
                result = calculate(history(start, end, "32.2554"), start, end, end)
                self.assertEqual(result["subscription_coverage"]["known_seconds"], hours * 3600)
                self.assertAlmostEqual(result["subscription_cost"], 32.2554 * hours / month_hours, places=14)

    def test_complete_calendar_months_keep_historical_amounts_and_leap_year(self):
        start = datetime(2028, 2, 1, tzinfo=PARIS)
        change = datetime(2028, 3, 1, tzinfo=PARIS)
        end = datetime(2028, 4, 1, tzinfo=PARIS)
        snapshot = history(start, end)
        snapshot["intervals"] = [interval(start, change, "20"), interval(change, end, "35")]
        result = calculate(snapshot, start, end, end)
        self.assertEqual(result["subscription_cost"], 55)
        self.assertEqual(result["subscription_status"], "ok")

    def test_a_persisted_billing_calendar_is_not_replaced_by_chart_timezone(self):
        start = datetime(2026, 3, 1, 0, 6, tzinfo=PARIS)
        end = start + timedelta(hours=1)
        result = calculate(history(start, end, "744", zone="UTC"), start, end, end)
        # UTC February lasts until 01:00 Paris: 54 min February, 6 min March.
        self.assertAlmostEqual(result["subscription_cost"], 744 * (0.9 / 672 + 0.1 / 744), places=14)


class JournalValidationTests(unittest.TestCase):
    def test_journal_restore_copies_and_validates_continuity(self):
        snapshot = history()
        restored = restore(snapshot, snapshot["recorded_until"])
        restored["intervals"].clear()
        self.assertEqual(len(snapshot["intervals"]), 1)

    def test_invalid_or_overlapping_history_is_rejected(self):
        cases = []
        missing = history()
        missing["intervals"] = []
        cases.append(missing)
        overlapping = history()
        overlapping["intervals"].append(deepcopy(overlapping["intervals"][0]))
        cases.append(overlapping)
        reversed_interval = history()
        reversed_interval["intervals"][0]["end"] = (START - timedelta(seconds=1)).isoformat()
        cases.append(reversed_interval)
        naive = history()
        naive["intervals"][0]["start"] = "2026-12-08T00:06:00"
        cases.append(naive)
        wrong_start = history()
        wrong_start["true_start"] = (START - timedelta(days=1)).isoformat()
        cases.append(wrong_start)
        for value in ["-1", "NaN", "Infinity", True, None]:
            invalid_rate = history()
            invalid_rate["intervals"][0]["monthly_ttc"] = value
            cases.append(invalid_rate)
        invalid_zone = history()
        invalid_zone["intervals"][0]["time_zone"] = "Not/A_Zone"
        cases.append(invalid_zone)
        for snapshot in cases:
            with self.subTest(snapshot=snapshot):
                with self.assertRaises(ValueError):
                    restore(snapshot, snapshot["recorded_until"])

    def test_tail_cannot_overlap_the_recorded_past(self):
        snapshot = history(tail=True)
        snapshot["open_tail"]["start"] = START.isoformat()
        with self.assertRaises(ValueError):
            calculate(snapshot, START, START + timedelta(hours=2), START + timedelta(hours=2))

    def test_aware_positive_ranges_are_required(self):
        for start, end, now in [
            (START.replace(tzinfo=None), START + timedelta(hours=1), START),
            (START, START, START),
            (START, START - timedelta(hours=1), START),
        ]:
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    calculate(history(), start, end, now)


if __name__ == "__main__":
    unittest.main()

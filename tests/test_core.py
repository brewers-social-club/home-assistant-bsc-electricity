"""Accounting regression tests; run with Python's standard-library unittest.

These tests load the pure accounting module without importing Home Assistant.
Expected prices are calculated from the supplied contract, not from production
constants, so a unit conversion or a missing cost component is detectable.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sys
import types
import unittest
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_PATH = ROOT / "custom_components" / "bsc_teleinfo_cost"
PACKAGE = "_bsc_accounting_tests"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(PACKAGE_PATH)]
sys.modules[PACKAGE] = package
spec = importlib.util.spec_from_file_location(f"{PACKAGE}.core", PACKAGE_PATH / "core.py")
assert spec is not None and spec.loader is not None
core = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = core
spec.loader.exec_module(core)

Ledger = core.Ledger
Tariff = core.Tariff
parse_energy = core.parse_energy
parse_power = core.parse_power
decode_period = core.decode_period
month_fraction = core.month_fraction
D = Decimal
T0 = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
PARIS = ZoneInfo("Europe/Paris")
PERIODS = ("HPH", "HCH", "HPB", "HCB")
MAPPING = {1: "HCB", 2: "HPB", 3: "HCH", 4: "HPH"}
RATES = {
    "supply": "0.10218",
    "guarantees": "0.00267",
    "obligations": "0.01458",
    "distribution_hph": "0.07720",
    "distribution_hch": "0.04090",
    "distribution_hpb": "0.01710",
    "distribution_hcb": "0.01200",
    "subscription_supply": "14.08",
    "subscription_distribution": "11.13",
    "excise": "0.03062",
    "vat": "20",
    "cta": "15",
}


def observe(ledger, period, value, *, at=T0, unit="kWh", source=None):
    """Supply the identity of a persistent register along with its reading."""
    return ledger.observe(period, value, unit, source or f"sensor.{period.lower()}", at)


def initialized_ledger():
    ledger = Ledger(RATES)
    for period in PERIODS:
        observe(ledger, period, "100")
    return ledger


class TariffTests(unittest.TestCase):
    def test_contract_components_and_tax_basis(self):
        tariff = Tariff.from_config(RATES)
        expected = {
            "HPH": ("0.19663", "0.272700"),
            "HCH": ("0.16033", "0.229140"),
            "HPB": ("0.13653", "0.200580"),
            "HCB": ("0.13143", "0.194460"),
        }
        for period, (htt, ttc) in expected.items():
            with self.subTest(period=period):
                self.assertEqual(tariff.unit_htt(period), D(htt))
                self.assertEqual(tariff.unit_ttc(period), D(ttc))
        self.assertEqual(tariff.monthly_htt(), D("25.21"))
        # CTA applies to the distribution subscription only; VAT also covers CTA.
        self.assertEqual(tariff.monthly_ttc(), D("32.2554"))

    def test_zero_taxes_can_be_explicitly_configured(self):
        tariff = Tariff.from_config({**RATES, "excise": 0, "cta": 0, "vat": 0})
        self.assertEqual(tariff.unit_ttc("HPH"), D("0.19663"))
        self.assertEqual(tariff.monthly_ttc(), D("25.21"))

    def test_bad_or_nonfinite_tariffs_are_rejected(self):
        cases = [("supply", -1), ("supply", True), ("excise", "NaN"),
                 ("guarantees", "Infinity"), ("cta", 101), ("vat", 101)]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                with self.assertRaises(ValueError):
                    Tariff.from_config({**RATES, key: value})


class InputTests(unittest.TestCase):
    def test_wh_kwh_and_mwh_normalize_without_losing_resolution(self):
        cases = [("000001234", "Wh", "1.234"), ("1.234", "kWh", "1.234"),
                 ("0.001234", "MWh", "1.234"), ("0", "Wh", "0"),
                 ("123456789", "Wh", "123456.789")]
        for raw, unit, expected in cases:
            with self.subTest(raw=raw, unit=unit):
                self.assertEqual(parse_energy(raw, unit), D(expected))

    def test_invalid_energy_states_do_not_become_zero(self):
        for raw in (None, True, False, "unknown", "unavailable", "", "bad", "NaN",
                    "sNaN", "Infinity", "-Infinity", "-0.001", "12 VA"):
            with self.subTest(raw=raw):
                self.assertIsNone(parse_energy(raw, "kWh"))
        for unit in (None, "", "W", "VA", "kVA"):
            with self.subTest(unit=unit):
                self.assertIsNone(parse_energy("123", unit))

    def test_apparent_power_is_never_interpreted_as_active_power(self):
        self.assertEqual(parse_power("6000", "W"), D("6"))
        self.assertEqual(parse_power("6", "kW"), D("6"))
        for unit in ("VA", "kVA", "Wh", None):
            with self.subTest(unit=unit):
                self.assertIsNone(parse_power("6000", unit))


class PeriodTests(unittest.TestCase):
    def test_stge_uses_distributor_bits_not_supplier_bits(self):
        for index in range(1, 5):
            for supplier_index_bits in (0, 1, 5, 9):
                # Standard-mode bit and an independent supplier index.
                word = (1 << 17) | ((index - 1) << 14) | (supplier_index_bits << 10)
                with self.subTest(index=index, supplier=supplier_index_bits):
                    self.assertEqual(decode_period(f"{word:08X}", "stge_hex", MAPPING),
                                     MAPPING[index])
                    self.assertEqual(decode_period(str(word), "stge_decimal", MAPPING),
                                     MAPPING[index])

    def test_digit_only_hex_is_not_autodetected_as_decimal(self):
        self.assertEqual(decode_period("00004000", "stge_hex", MAPPING), "HPB")
        self.assertEqual(decode_period("00004000", "stge_decimal", MAPPING), "HCB")

    def test_bad_clock_or_bad_period_does_not_guess_a_tariff(self):
        self.assertIsNone(decode_period("00010000", "stge_hex", MAPPING))
        for raw in (None, True, "unknown", "unavailable", "garbage", "100000000", "-1"):
            with self.subTest(raw=raw):
                self.assertIsNone(decode_period(raw, "stge_hex", MAPPING))
        for raw in ("0", "5", "1.0", True, "BASE", "HP", "HC"):
            with self.subTest(raw=raw):
                self.assertIsNone(decode_period(raw, "distributor_index", MAPPING))
        self.assertIsNone(decode_period("00000000", "stge_hex", {}))
        self.assertIsNone(decode_period("00000000", "stge_hex", {1: "BASE"}))
        self.assertIsNone(decode_period("HPH", "none", MAPPING))

    def test_explicit_labels_and_user_mapping_are_respected(self):
        self.assertEqual(decode_period(" hch ", "label", {}), "HCH")
        self.assertEqual(decode_period("4", "distributor_index", MAPPING), "HPH")
        custom = {1: "HPH", 2: "HCH", 3: "HPB", 4: "HCB"}
        self.assertEqual(decode_period("00000000", "stge_hex", custom), "HPH")
        self.assertIsNone(decode_period("BASE", "label", MAPPING))


class LedgerTests(unittest.TestCase):
    def test_first_reading_is_baseline_not_billable_history(self):
        ledger = Ledger(RATES)
        self.assertFalse(ledger.initialized)
        self.assertFalse(ledger.ready)
        for period in PERIODS:
            self.assertEqual(observe(ledger, period, "123456.789"), D("0"))
        self.assertTrue(ledger.initialized)
        self.assertTrue(ledger.ready)
        self.assertEqual(ledger.total_energy, D("0"))
        self.assertEqual(ledger.cost_htt, D("0"))
        self.assertEqual(ledger.cost_ttc, D("0"))

    def test_four_period_costs_work_without_active_tariff_sensor(self):
        ledger = initialized_ledger()
        self.assertIsNone(decode_period("unavailable", "none", MAPPING))
        # Different units, but one additional kWh on each independently mapped register.
        for period, raw, unit in (("HPH", "101000", "Wh"), ("HCH", "101", "kWh"),
                                  ("HPB", "0.101", "MWh"), ("HCB", "101", "kWh")):
            observe(ledger, period, raw, unit=unit, at=T0 + timedelta(minutes=1))
        self.assertEqual(ledger.total_energy, D("4"))
        self.assertEqual(ledger.cost_htt, D("0.62492"))
        self.assertEqual(ledger.cost_ttc, D("0.89688"))
        self.assertTrue(ledger.ready)

    def test_invalid_reading_preserves_baseline_and_recovers_missing_usage(self):
        ledger = initialized_ledger()
        observe(ledger, "HPH", "unavailable", at=T0 + timedelta(seconds=10))
        self.assertFalse(ledger.ready)
        self.assertEqual(ledger.records["HPH"]["baseline"], D("100"))
        self.assertEqual(ledger.cost_ttc, D("0"))
        self.assertEqual(observe(ledger, "HPH", "102", at=T0 + timedelta(minutes=2)), D("2"))
        self.assertEqual(ledger.cost_ttc, D("0.5454"))
        self.assertTrue(ledger.ready)

    def test_transient_zero_does_not_rebill_the_lifetime_register(self):
        ledger = initialized_ledger()
        observe(ledger, "HPH", "101", at=T0 + timedelta(seconds=10))
        observe(ledger, "HPH", "0", at=T0 + timedelta(seconds=20))
        self.assertEqual(ledger.records["HPH"]["status"], "index_decreased")
        self.assertEqual(ledger.records["HPH"]["baseline"], D("101"))
        self.assertEqual(observe(ledger, "HPH", "102", at=T0 + timedelta(seconds=30)), D("1"))
        self.assertEqual(ledger.total_energy, D("2"))
        self.assertEqual(ledger.cost_htt, D("0.39326"))

    def test_json_restart_and_catchup_are_idempotent(self):
        ledger = initialized_ledger()
        observe(ledger, "HPH", "101.123", at=T0 + timedelta(minutes=1))
        saved = json.loads(json.dumps(ledger.snapshot()))
        restored = Ledger(RATES, saved)
        self.assertEqual(restored.snapshot(), saved)
        self.assertEqual(restored.cost_ttc, ledger.cost_ttc)
        self.assertEqual(observe(restored, "HPH", "105.123", at=T0 + timedelta(hours=1)), D("4"))
        expected = D("5.123") * D("0.2727")
        self.assertEqual(restored.cost_ttc, expected)
        self.assertEqual(observe(restored, "HPH", "105.123", at=T0 + timedelta(hours=1)), D("0"))
        self.assertEqual(restored.cost_ttc, expected)
        self.assertTrue(any("absent" in note for note in restored.notes))

    def test_rate_change_preserves_past_and_settles_gap_at_previous_rate(self):
        ledger = initialized_ledger()
        observe(ledger, "HPH", "101", at=T0 + timedelta(minutes=1))
        changed = Ledger({**RATES, "supply": "0.20218"}, ledger.snapshot())
        self.assertEqual(changed.cost_htt, D("0.19663"))
        # Consumption accumulated while down cannot be timed exactly: old rate is explicit.
        observe(changed, "HPH", "103", at=T0 + timedelta(hours=1))
        self.assertEqual(changed.cost_htt, D("0.58989"))
        self.assertTrue(any("previous tariff" in note for note in changed.notes))
        observe(changed, "HPH", "104", at=T0 + timedelta(hours=1, minutes=1))
        self.assertEqual(changed.total_energy, D("4"))
        self.assertEqual(changed.cost_htt, D("0.88652"))
        self.assertEqual(changed.cost_ttc, D("1.2108"))

    def test_rate_change_with_unchanged_index_applies_to_next_increment(self):
        ledger = initialized_ledger()
        changed = Ledger({**RATES, "supply": "0.20218"}, ledger.snapshot())
        observe(changed, "HPH", "100", at=T0 + timedelta(minutes=1))
        observe(changed, "HPH", "101", at=T0 + timedelta(minutes=2))
        self.assertEqual(changed.cost_htt, D("0.29663"))
        self.assertEqual(changed.cost_ttc, D("0.3927"))

    def test_source_reassignment_preserves_totals_and_does_not_bill_new_history(self):
        ledger = initialized_ledger()
        observe(ledger, "HPH", "101", at=T0 + timedelta(minutes=1))
        self.assertEqual(observe(ledger, "HPH", "8000", source="sensor.replacement",
                                 at=T0 + timedelta(minutes=2)), D("0"))
        self.assertEqual(ledger.total_energy, D("1"))
        observe(ledger, "HPH", "8001", source="sensor.replacement", at=T0 + timedelta(minutes=3))
        self.assertEqual(ledger.total_energy, D("2"))
        self.assertEqual(ledger.cost_htt, D("0.39326"))
        self.assertTrue(any("source changed" in note for note in ledger.notes))

    def test_explicit_reset_rebases_without_resetting_costs(self):
        ledger = initialized_ledger()
        observe(ledger, "HCB", "102", at=T0 + timedelta(minutes=1))
        observe(ledger, "HCB", "0", at=T0 + timedelta(minutes=2))
        self.assertFalse(ledger.ready)
        self.assertTrue(ledger.rebase("HCB", "0", "kWh", "sensor.hcb", T0 + timedelta(minutes=3)))
        self.assertTrue(ledger.ready)
        observe(ledger, "HCB", "1", at=T0 + timedelta(minutes=4))
        self.assertEqual(ledger.total_energy, D("3"))
        self.assertEqual(ledger.cost_ttc, D("0.58338"))

    def test_stale_timestamp_cannot_move_baseline_forward(self):
        ledger = initialized_ledger()
        self.assertEqual(observe(ledger, "HPH", "1000", at=T0 - timedelta(minutes=1)), D("0"))
        self.assertEqual(ledger.records["HPH"]["status"], "clock_reversed")
        self.assertEqual(ledger.records["HPH"]["baseline"], D("100"))
        self.assertEqual(observe(ledger, "HPH", "101", at=T0 + timedelta(minutes=1)), D("1"))

    def test_corrupt_saved_cost_fails_instead_of_erasing_history(self):
        saved = initialized_ledger().snapshot()
        saved["records"]["HPH"]["cost_htt"] = "NaN"
        with self.assertRaises(ValueError):
            Ledger(RATES, saved)


class FixedCostTests(unittest.TestCase):
    def test_complete_months_include_leap_year_and_dst(self):
        ranges = ((2024, 2, 2024, 3), (2026, 3, 2026, 4), (2026, 10, 2026, 11),
                  (2026, 12, 2027, 1))
        for year1, month1, year2, month2 in ranges:
            with self.subTest(year=year1, month=month1):
                begin = datetime(year1, month1, 1, tzinfo=PARIS)
                end = datetime(year2, month2, 1, tzinfo=PARIS)
                self.assertEqual(month_fraction(begin, end, "Europe/Paris"), D("1"))

    def test_partial_month_and_multi_month_fractions(self):
        start = datetime(2026, 12, 1, tzinfo=PARIS)
        half = datetime(2026, 12, 16, 12, tzinfo=PARIS)
        end = datetime(2027, 2, 1, tzinfo=PARIS)
        self.assertEqual(month_fraction(start, half, "Europe/Paris"), D("0.5"))
        self.assertEqual(month_fraction(start, end, "Europe/Paris"), D("2"))
        self.assertEqual(month_fraction(end, start, "Europe/Paris"), D("0"))

    def test_dst_day_uses_actual_seconds_in_calendar_month(self):
        start = datetime(2026, 3, 29, tzinfo=PARIS)
        end = datetime(2026, 3, 30, tzinfo=PARIS)
        # Spring-forward day has 23 hours, the whole March calendar month 743.
        self.assertEqual(month_fraction(start, end, "Europe/Paris"), D(23) / D(743))

    def test_fixed_charge_is_separate_and_survives_restart(self):
        start = datetime(2026, 12, 1, tzinfo=PARIS)
        end = datetime(2027, 1, 1, tzinfo=PARIS)
        ledger = Ledger(RATES)
        ledger.accrue_fixed(start, "Europe/Paris")
        ledger = Ledger(RATES, json.loads(json.dumps(ledger.snapshot())))
        ledger.accrue_fixed(end, "Europe/Paris")
        ledger.accrue_fixed(end, "Europe/Paris")
        self.assertEqual(ledger.fixed_htt, D("25.21"))
        self.assertEqual(ledger.fixed_ttc, D("32.2554"))
        self.assertEqual(ledger.cost_ttc, D("0"))

    def test_new_subscription_settles_gap_using_old_amount(self):
        start = datetime(2026, 12, 1, tzinfo=PARIS)
        january = datetime(2027, 1, 1, tzinfo=PARIS)
        february = datetime(2027, 2, 1, tzinfo=PARIS)
        ledger = Ledger(RATES)
        ledger.accrue_fixed(start, "Europe/Paris")
        changed = Ledger({**RATES, "subscription_supply": "24.08"}, ledger.snapshot())
        changed.accrue_fixed(january, "Europe/Paris")
        self.assertEqual(changed.fixed_htt, D("25.21"))
        changed.accrue_fixed(february, "Europe/Paris")
        self.assertEqual(changed.fixed_htt, D("60.42"))
        self.assertEqual(changed.fixed_ttc, D("76.5108"))

    def test_subscription_start_is_independent_of_an_old_tic_reading(self):
        ledger = Ledger(RATES)
        old_reading = T0 - timedelta(days=2)
        observe(ledger, "HPH", "100", at=old_reading)
        ledger.accrue_fixed(T0, "Europe/Paris")
        history = ledger.subscription_snapshot()
        self.assertEqual(ledger.started_at, old_reading.isoformat())
        self.assertEqual(history["true_start"], T0.isoformat())
        self.assertEqual(history["known_from"], T0.isoformat())
        self.assertEqual(history["intervals"], [])
        self.assertEqual(ledger.fixed_ttc, D("0"))

    def test_frequent_fixed_updates_coalesce_and_query_copies_are_read_only(self):
        ledger = Ledger(RATES)
        ledger.accrue_fixed(T0, "Europe/Paris")
        for seconds in range(10, 301, 10):
            ledger.accrue_fixed(T0 + timedelta(seconds=seconds), "Europe/Paris")
        before = ledger.snapshot()
        history = ledger.subscription_snapshot()
        self.assertEqual(len(history["intervals"]), 1)
        self.assertEqual(history["intervals"][0]["start"], T0.isoformat())
        self.assertEqual(history["intervals"][0]["end"], (T0 + timedelta(minutes=5)).isoformat())
        self.assertEqual(D(history["open_tail"]["monthly_ttc"]), D("32.2554"))
        history["intervals"][0]["monthly_ttc"] = "999"
        history["open_tail"]["monthly_ttc"] = "999"
        self.assertEqual(ledger.snapshot(), before)
        restored = Ledger(RATES, json.loads(json.dumps(before)))
        self.assertEqual(restored.snapshot(), before)
        returned = ledger.snapshot()
        returned["fixed_history"]["intervals"].clear()
        self.assertEqual(ledger.snapshot(), before)

    def test_fixed_journal_keeps_old_gap_rate_and_new_open_tail_rate(self):
        start = datetime(2026, 12, 1, tzinfo=PARIS)
        january = datetime(2027, 1, 1, tzinfo=PARIS)
        february = datetime(2027, 2, 1, tzinfo=PARIS)
        ledger = Ledger(RATES)
        ledger.accrue_fixed(start, "Europe/Paris")
        changed = Ledger({**RATES, "subscription_supply": "24.08"}, ledger.snapshot())
        changed.accrue_fixed(january, "Europe/Paris")
        history = changed.subscription_snapshot()
        self.assertEqual(D(history["intervals"][0]["monthly_ttc"]), D("32.2554"))
        self.assertEqual(D(history["open_tail"]["monthly_ttc"]), D("44.2554"))
        changed.accrue_fixed(february, "Europe/Paris")
        history = changed.subscription_snapshot()
        self.assertEqual([D(item["monthly_ttc"]) for item in history["intervals"]], [D("32.2554"), D("44.2554")])
        self.assertEqual(history["intervals"][1]["start"], january.isoformat())
        self.assertEqual(changed.fixed_ttc, D("76.5108"))

    def test_legacy_fixed_totals_survive_without_inventing_prior_rate_history(self):
        start = datetime(2026, 12, 1, tzinfo=PARIS)
        checkpoint = datetime(2026, 12, 3, tzinfo=PARIS)
        resumed = checkpoint + timedelta(hours=1)
        ledger = Ledger(RATES)
        observe(ledger, "HPH", "100", at=start - timedelta(days=1))
        ledger.accrue_fixed(start, "Europe/Paris")
        ledger.accrue_fixed(checkpoint, "Europe/Paris")
        saved = ledger.snapshot()
        del saved["fixed_history"]
        restored = Ledger({**RATES, "subscription_supply": "24.08"}, saved)
        history = restored.subscription_snapshot()
        self.assertIsNone(history["true_start"])
        self.assertEqual(history["known_from"], checkpoint.isoformat())
        self.assertEqual(history["recorded_until"], checkpoint.isoformat())
        self.assertEqual(history["intervals"], [])
        self.assertIsNone(history["open_tail"])
        self.assertEqual(restored.fixed_ttc, ledger.fixed_ttc)
        restored.accrue_fixed(resumed, "Europe/Paris")
        history = restored.subscription_snapshot()
        self.assertEqual(history["intervals"][0]["start"], checkpoint.isoformat())
        self.assertEqual(D(history["intervals"][0]["monthly_ttc"]), D("32.2554"))
        self.assertEqual(D(history["open_tail"]["monthly_ttc"]), D("44.2554"))
        self.assertIsNone(history["true_start"])
        self.assertEqual(restored.fixed_ttc, ledger.fixed_ttc + D("32.2554") / D(744))
        self.assertEqual(Ledger(RATES, restored.snapshot()).subscription_snapshot(), history)

    def test_legacy_empty_fixed_ledger_acquires_a_real_start_on_first_accrual(self):
        saved = Ledger(RATES).snapshot()
        del saved["fixed_history"]
        ledger = Ledger(RATES, saved)
        ledger.accrue_fixed(T0, "Europe/Paris")
        self.assertEqual(ledger.subscription_snapshot()["true_start"], T0.isoformat())

    def test_same_timestamp_rate_change_does_not_rewrite_prior_intervals(self):
        ledger = Ledger(RATES)
        ledger.accrue_fixed(T0, "Europe/Paris")
        end = T0 + timedelta(hours=1)
        ledger.accrue_fixed(end, "Europe/Paris")
        changed = Ledger({**RATES, "subscription_supply": "24.08"}, ledger.snapshot())
        original_cost = changed.fixed_ttc
        changed.accrue_fixed(end, "Europe/Paris")
        history = changed.subscription_snapshot()
        self.assertEqual(len(history["intervals"]), 1)
        self.assertEqual(D(history["intervals"][0]["monthly_ttc"]), D("32.2554"))
        self.assertEqual(D(history["open_tail"]["monthly_ttc"]), D("44.2554"))
        self.assertEqual(changed.fixed_ttc, original_cost)

    def test_clock_reversal_preserves_fixed_journal_and_old_rates(self):
        ledger = Ledger(RATES)
        ledger.accrue_fixed(T0, "Europe/Paris")
        ledger.accrue_fixed(T0 + timedelta(hours=1), "Europe/Paris")
        before = ledger.snapshot()
        ledger.accrue_fixed(T0, "UTC")
        self.assertEqual(ledger.snapshot(), before)

    def test_fixed_journal_records_calendar_changes_instead_of_repricing(self):
        ledger = Ledger(RATES)
        ledger.accrue_fixed(T0, "Europe/Paris")
        ledger.accrue_fixed(T0 + timedelta(hours=1), "Europe/Paris")
        ledger.accrue_fixed(T0 + timedelta(hours=2), "UTC")
        history = ledger.subscription_snapshot()
        self.assertEqual([item["time_zone"] for item in history["intervals"]], ["Europe/Paris", "UTC"])
        self.assertEqual(history["open_tail"]["time_zone"], "UTC")

    def test_corrupt_fixed_journal_blocks_restore_without_touching_original_snapshot(self):
        ledger = Ledger(RATES)
        ledger.accrue_fixed(T0, "Europe/Paris")
        ledger.accrue_fixed(T0 + timedelta(hours=1), "Europe/Paris")
        saved = ledger.snapshot()
        saved["fixed_history"]["intervals"][0]["end"] = (T0 + timedelta(hours=2)).isoformat()
        original = json.loads(json.dumps(saved))
        with self.assertRaises(ValueError):
            Ledger(RATES, saved)
        self.assertEqual(saved, original)

    def test_naive_timestamps_are_rejected(self):
        naive = datetime(2026, 12, 7)
        with self.assertRaises(ValueError):
            month_fraction(naive, T0, "Europe/Paris")
        with self.assertRaises(ValueError):
            Ledger(RATES).accrue_fixed(naive, "Europe/Paris")
        with self.assertRaises(ValueError):
            observe(Ledger(RATES), "HPH", "100", at=naive)


if __name__ == "__main__":
    unittest.main()

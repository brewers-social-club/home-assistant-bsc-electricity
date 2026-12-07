"""Regression tests for the explicit civil-time tariff calendar; no HA required."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo
import importlib.util
from pathlib import Path
import sys
import unittest
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "custom_components" / "bsc_teleinfo_cost" / "tariff_calendar.py"
MODULE_NAME = "_bsc_explicit_calendar_tests"
spec = importlib.util.spec_from_file_location(MODULE_NAME, MODULE_PATH)
assert spec is not None and spec.loader is not None
calendar_module = importlib.util.module_from_spec(spec)
sys.modules[MODULE_NAME] = calendar_module
spec.loader.exec_module(calendar_module)

TariffCalendar = calendar_module.TariffCalendar
validate = calendar_module.validate_calendar_config
PARIS = ZoneInfo("Europe/Paris")


def local(year, month, day, clock):
    parts = [int(value) for value in clock.split(":")]
    return datetime(year, month, day, *parts, tzinfo=PARIS)


class CalendarPeriodTests(unittest.TestCase):
    def setUp(self):
        self.calendar = TariffCalendar.from_config({})

    def test_timezone_is_explicit(self):
        self.assertEqual(calendar_module.CALENDAR_TIME_ZONE, "Europe/Paris")

    def test_summer_boundaries_are_half_open(self):
        cases = {
            "00:05:59": "HPB", "00:06:00": "HCB",
            "05:05:59": "HCB", "05:06:00": "HPB",
            "06:06:00": "HPB", "14:06:00": "HPB",
            "15:05:59": "HPB", "15:06:00": "HCB",
            "16:06:00": "HCB", "18:05:59": "HCB",
            "18:06:00": "HPB", "23:59:59": "HPB",
        }
        for clock, expected in cases.items():
            with self.subTest(clock=clock):
                self.assertEqual(self.calendar.period_at(local(2026, 6, 1, clock)), expected)

    def test_winter_boundaries_are_half_open(self):
        cases = {
            "00:05:59": "HPH", "00:06:00": "HCH",
            "05:06:00": "HCH", "06:05:59": "HCH",
            "06:06:00": "HPH", "14:05:59": "HPH",
            "14:06:00": "HCH", "15:06:00": "HCH",
            "16:05:59": "HCH", "16:06:00": "HPH",
            "18:06:00": "HPH", "23:59:59": "HPH",
        }
        for clock, expected in cases.items():
            with self.subTest(clock=clock):
                self.assertEqual(self.calendar.period_at(local(2026, 12, 1, clock)), expected)

    def test_seasons_change_at_local_midnight_on_april_and_november_first(self):
        cases = ((3, 31, "23:59:59", "HPH"), (4, 1, "00:00:00", "HPB"),
                 (10, 31, "23:59:59", "HPB"), (11, 1, "00:00:00", "HPH"))
        for month, day, clock, expected in cases:
            with self.subTest(month=month, day=day):
                self.assertEqual(self.calendar.period_at(local(2026, month, day, clock)), expected)
        # April starts on March 31 at 22:00 UTC in this DST-observing zone.
        self.assertEqual(self.calendar.period_at(datetime(2026, 3, 31, 22, tzinfo=timezone.utc)), "HPB")
        # November starts on October 31 at 23:00 UTC after the autumn clock change.
        self.assertEqual(self.calendar.period_at(datetime(2026, 10, 31, 23, tzinfo=timezone.utc)), "HPH")

    def test_circular_seasons_can_cross_new_year(self):
        calendar = TariffCalendar.from_config({"low_season_start": "11-01", "high_season_start": "04-01"})
        for year, month, day, expected in ((2026, 11, 1, "HPB"), (2027, 1, 1, "HPB"),
                                            (2027, 3, 31, "HPB"), (2027, 4, 1, "HPH")):
            with self.subTest(year=year, month=month, day=day):
                self.assertEqual(calendar.period_at(local(year, month, day, "12:00")), expected)

    def test_leap_year_date_and_annual_season_boundaries(self):
        calendar = TariffCalendar.from_config({"low_season_start": "03-01", "high_season_start": "11-01"})
        self.assertEqual(calendar.period_at(local(2024, 2, 29, "12:00")), "HPH")
        self.assertEqual(calendar.period_at(local(2024, 3, 1, "12:00")), "HPB")
        self.assertEqual(calendar.period_at(local(2025, 2, 28, "12:00")), "HPH")
        self.assertEqual(calendar.period_at(local(2025, 3, 1, "12:00")), "HPB")

    def test_spring_dst_utc_instants_follow_paris_clock(self):
        calendar = TariffCalendar.from_config({
            "winter_offpeak_1_start": "01:30", "winter_offpeak_1_end": "03:00",
            "winter_offpeak_2_start": "00:00", "winter_offpeak_2_end": "00:00",
        })
        self.assertEqual(calendar.period_at(datetime(2026, 3, 29, 0, 29, tzinfo=timezone.utc)), "HPH")
        self.assertEqual(calendar.period_at(datetime(2026, 3, 29, 0, 30, tzinfo=timezone.utc)), "HCH")
        self.assertEqual(calendar.period_at(datetime(2026, 3, 29, 0, 59, 59, tzinfo=timezone.utc)), "HCH")
        self.assertEqual(calendar.period_at(datetime(2026, 3, 29, 1, 0, tzinfo=timezone.utc)), "HPH")

    def test_autumn_dst_repeated_hour_uses_same_civil_window(self):
        calendar = TariffCalendar.from_config({
            "summer_offpeak_1_start": "01:30", "summer_offpeak_1_end": "03:00",
            "summer_offpeak_2_start": "00:00", "summer_offpeak_2_end": "00:00",
        })
        first = datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc)
        second = datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc)
        self.assertEqual(first.astimezone(PARIS).fold, 0)
        self.assertEqual(second.astimezone(PARIS).fold, 1)
        self.assertEqual(calendar.period_at(first), "HCB")
        self.assertEqual(calendar.period_at(second), "HCB")
        self.assertEqual(calendar.period_at(datetime(2026, 10, 25, 2, 0, tzinfo=timezone.utc)), "HPB")

    def test_input_timezone_cannot_override_french_tariff_zone(self):
        instant = datetime(2026, 6, 1, 13, 6, tzinfo=timezone.utc)
        foreign_clock = instant.astimezone(timezone(timedelta(hours=9)))
        self.assertEqual(self.calendar.period_at(instant), "HCB")
        self.assertEqual(self.calendar.period_at(foreign_clock), "HCB")

    def test_window_wrapping_midnight(self):
        calendar = TariffCalendar.from_config({
            "summer_offpeak_1_start": "22:00", "summer_offpeak_1_end": "02:00",
            "summer_offpeak_2_start": "00:00", "summer_offpeak_2_end": "00:00",
        })
        for clock, expected in (("21:59:59", "HPB"), ("22:00", "HCB"),
                                ("23:59:59", "HCB"), ("00:00", "HCB"),
                                ("01:59:59", "HCB"), ("02:00", "HPB")):
            with self.subTest(clock=clock):
                self.assertEqual(calendar.period_at(local(2026, 6, 1, clock)), expected)

    def test_aware_datetime_is_required(self):
        class NoOffset(tzinfo):
            def utcoffset(self, value):
                return None

        for invalid in (datetime(2026, 6, 1), datetime(2026, 6, 1, tzinfo=NoOffset())):
            with self.subTest(value=invalid):
                with self.assertRaises(ValueError):
                    self.calendar.period_at(invalid)
        with self.assertRaises(TypeError):
            self.calendar.period_at("2026-06-01T00:00:00Z")


class CalendarValidationTests(unittest.TestCase):
    def test_defaults_and_zero_seconds_time_selector_format(self):
        self.assertEqual(validate({}), {})
        values = {key: value + ":00" for key, value in calendar_module.CALENDAR_DEFAULTS.items() if "offpeak" in key}
        self.assertEqual(validate(values), {})
        self.assertEqual(TariffCalendar.from_config(values).period_at(local(2026, 6, 1, "15:06")), "HCB")

    def test_malformed_and_non_annual_dates_are_rejected(self):
        for raw in ("02-29", "02-30", "04-31", "13-01", "00-01", "04-00", "4-1", "2026-04-01", "", None, True, 401):
            with self.subTest(raw=raw):
                config = {"low_season_start": raw}
                self.assertEqual(validate(config)["low_season_start"], "invalid_calendar_date")
                with self.assertRaises(ValueError):
                    TariffCalendar.from_config(config)

    def test_duplicate_season_dates_have_field_error(self):
        self.assertEqual(validate({"high_season_start": "04-01"}), {"high_season_start": "duplicate_season_start"})

    def test_malformed_times_and_nonzero_seconds_are_rejected(self):
        for raw in ("24:00", "00:60", "6:06", "00:06:01", "00:06:30", "00:06:00.0", "00:06Z", "", None, True, 6):
            with self.subTest(raw=raw):
                config = {"winter_offpeak_1_start": raw}
                self.assertEqual(validate(config)["winter_offpeak_1_start"], "invalid_calendar_time")
                with self.assertRaises(ValueError):
                    TariffCalendar.from_config(config)

    def test_first_window_must_be_nonempty_for_each_season(self):
        for season in ("summer", "winter"):
            with self.subTest(season=season):
                values = {f"{season}_offpeak_1_start": "00:06", f"{season}_offpeak_1_end": "00:06:00"}
                self.assertEqual(validate(values), {f"{season}_offpeak_1_end": "empty_calendar_window"})

    def test_equal_second_endpoints_disable_second_window(self):
        values = {"summer_offpeak_2_start": "15:06", "summer_offpeak_2_end": "15:06:00"}
        self.assertEqual(validate(values), {})
        calendar = TariffCalendar.from_config(values)
        self.assertEqual(calendar.period_at(local(2026, 6, 1, "15:06")), "HPB")
        self.assertEqual(calendar.period_at(local(2026, 6, 1, "00:06")), "HCB")

    def test_overlapping_windows_include_both_sides_of_midnight(self):
        cases = (("01:00", "05:00", "04:00", "06:00"),
                 ("22:00", "02:00", "01:00", "03:00"),
                 ("22:00", "02:00", "21:00", "23:00"),
                 ("23:00", "01:00", "22:00", "02:00"),
                 ("22:00", "00:00", "23:00", "01:00"))
        for start1, end1, start2, end2 in cases:
            with self.subTest(first=(start1, end1), second=(start2, end2)):
                values = {"summer_offpeak_1_start": start1, "summer_offpeak_1_end": end1,
                          "summer_offpeak_2_start": start2, "summer_offpeak_2_end": end2}
                self.assertEqual(validate(values), {"summer_offpeak_2_start": "overlapping_calendar_windows"})

    def test_adjacent_windows_are_valid_at_midnight_and_other_boundaries(self):
        for start1, end1, start2, end2 in (("01:00", "03:00", "03:00", "04:00"),
                                          ("22:00", "02:00", "02:00", "04:00"),
                                          ("22:00", "00:00", "00:00", "02:00")):
            with self.subTest(first=(start1, end1), second=(start2, end2)):
                values = {"summer_offpeak_1_start": start1, "summer_offpeak_1_end": end1,
                          "summer_offpeak_2_start": start2, "summer_offpeak_2_end": end2}
                self.assertEqual(validate(values), {})

    def test_no_eight_hour_assumption_and_no_input_mutation(self):
        values = {"winter_offpeak_1_start": "01:00", "winter_offpeak_1_end": "02:00",
                  "winter_offpeak_2_start": "00:00", "winter_offpeak_2_end": "00:00"}
        original = dict(values)
        self.assertEqual(validate(values), {})
        calendar = TariffCalendar.from_config(values)
        self.assertEqual(values, original)
        self.assertEqual(calendar.period_at(local(2026, 12, 1, "01:30")), "HCH")
        self.assertEqual(calendar.period_at(local(2026, 12, 1, "02:00")), "HPH")


if __name__ == "__main__":
    unittest.main()

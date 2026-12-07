"""Explicit, user-configured tariff calendar in French local civil time.

This module does not infer a meter schedule and is not a fallback for TIC data.
It only determines a period when the user explicitly selects calendar mode.
Energy accounting continues to use the independent cumulative meter registers.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
import re
from typing import Any
from zoneinfo import ZoneInfo

CALENDAR_TIME_ZONE = "Europe/Paris"

CALENDAR_DEFAULTS = {
    "low_season_start": "04-01",
    "high_season_start": "11-01",
    "summer_offpeak_1_start": "00:06",
    "summer_offpeak_1_end": "05:06",
    "summer_offpeak_2_start": "15:06",
    "summer_offpeak_2_end": "18:06",
    "winter_offpeak_1_start": "00:06",
    "winter_offpeak_1_end": "06:06",
    "winter_offpeak_2_start": "14:06",
    "winter_offpeak_2_end": "16:06",
}

_SEASON_KEYS = ("low_season_start", "high_season_start")
_SCHEDULES = ("summer", "winter")
_DATE_PATTERN = re.compile(r"[0-9]{2}-[0-9]{2}")
_TIME_PATTERN = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?::00)?")
_MINUTES_PER_DAY = 24 * 60

MonthDay = tuple[int, int]
Window = tuple[int, int]


def _parse_month_day(raw: Any) -> MonthDay | None:
    """Accept only MM-DD dates that exist in every year, excluding February 29."""
    if not isinstance(raw, str) or not _DATE_PATTERN.fullmatch(raw.strip()):
        return None
    month, day = (int(part) for part in raw.strip().split("-"))
    try:
        date(2001, month, day)  # Deliberately validate against a non-leap year.
    except ValueError:
        return None
    return month, day


def _parse_minute(raw: Any) -> int | None:
    """Accept HH:MM and HA TimeSelector's HH:MM:00, without nonzero seconds."""
    if not isinstance(raw, str) or not _TIME_PATTERN.fullmatch(raw.strip()):
        return None
    hour, minute = (int(part) for part in raw.strip().split(":")[:2])
    return hour * 60 + minute


def _segments(window: Window) -> tuple[Window, ...]:
    """Split a recurring, half-open wall-clock interval around midnight."""
    start, end = window
    if start == end:
        return ()
    if start < end:
        return (window,)
    return tuple(segment for segment in ((start, _MINUTES_PER_DAY), (0, end)) if segment[0] < segment[1])


def _overlap(first: Window, second: Window) -> bool:
    return any(
        max(first_start, second_start) < min(first_end, second_end)
        for first_start, first_end in _segments(first)
        for second_start, second_end in _segments(second)
    )


def validate_calendar_config(mapping: Mapping[str, Any]) -> dict[str, str]:
    """Return field-specific UI error codes; unspecified fields use defaults.

    Equal endpoints disable only the second daily window. The first must have
    positive duration. Adjacent windows are permitted; overlaps are rejected.
    Neither daily duration nor the ordering of season starts is prescribed.
    """
    values = {**CALENDAR_DEFAULTS, **mapping}
    errors: dict[str, str] = {}
    dates: dict[str, MonthDay] = {}
    for key in _SEASON_KEYS:
        parsed_date = _parse_month_day(values[key])
        if parsed_date is None:
            errors[key] = "invalid_calendar_date"
        else:
            dates[key] = parsed_date
    if len(dates) == 2 and dates["low_season_start"] == dates["high_season_start"]:
        errors["high_season_start"] = "duplicate_season_start"

    for season in _SCHEDULES:
        parsed_times: dict[str, int] = {}
        for number in (1, 2):
            for edge in ("start", "end"):
                key = f"{season}_offpeak_{number}_{edge}"
                minute = _parse_minute(values[key])
                if minute is None:
                    errors[key] = "invalid_calendar_time"
                else:
                    parsed_times[key] = minute
        first_keys = (f"{season}_offpeak_1_start", f"{season}_offpeak_1_end")
        if all(key in parsed_times for key in first_keys):
            if parsed_times[first_keys[0]] == parsed_times[first_keys[1]]:
                errors[first_keys[1]] = "empty_calendar_window"
        if len(parsed_times) == 4:
            first = (parsed_times[first_keys[0]], parsed_times[first_keys[1]])
            second = (parsed_times[f"{season}_offpeak_2_start"], parsed_times[f"{season}_offpeak_2_end"])
            if _overlap(first, second):
                errors[f"{season}_offpeak_2_start"] = "overlapping_calendar_windows"
    return errors


@dataclass(frozen=True)
class TariffCalendar:
    """Validated annual seasons and recurring daily off-peak windows."""

    low_season_start: MonthDay
    high_season_start: MonthDay
    summer_offpeak: tuple[Window, ...]
    winter_offpeak: tuple[Window, ...]

    @classmethod
    def from_config(cls, mapping: Mapping[str, Any]) -> TariffCalendar:
        errors = validate_calendar_config(mapping)
        if errors:
            raise ValueError(f"Invalid tariff calendar: {errors}")
        values = {**CALENDAR_DEFAULTS, **mapping}
        low_start = _parse_month_day(values["low_season_start"])
        high_start = _parse_month_day(values["high_season_start"])
        assert low_start is not None and high_start is not None
        schedules: dict[str, tuple[Window, ...]] = {}
        for season in _SCHEDULES:
            windows = []
            for number in (1, 2):
                start = _parse_minute(values[f"{season}_offpeak_{number}_start"])
                end = _parse_minute(values[f"{season}_offpeak_{number}_end"])
                assert start is not None and end is not None
                if start != end:
                    windows.append((start, end))
            schedules[season] = tuple(windows)
        return cls(low_start, high_start, schedules["summer"], schedules["winter"])

    def period_at(self, aware_datetime: datetime) -> str:
        """Classify an instant in Europe/Paris, with inclusive starts/exclusive ends.

        UTC conversion also normalizes an aware local datetime created inside
        a daylight-saving gap. Both folds of a repeated civil hour follow the
        same configured clock windows.
        """
        if not isinstance(aware_datetime, datetime):
            raise TypeError("A timezone-aware datetime is required")
        if aware_datetime.tzinfo is None or aware_datetime.utcoffset() is None:
            raise ValueError("A timezone-aware datetime is required")
        local = aware_datetime.astimezone(timezone.utc).astimezone(ZoneInfo(CALENDAR_TIME_ZONE))
        day = (local.month, local.day)
        if self.low_season_start < self.high_season_start:
            low_season = self.low_season_start <= day < self.high_season_start
        else:
            low_season = day >= self.low_season_start or day < self.high_season_start
        windows = self.summer_offpeak if low_season else self.winter_offpeak
        minute = local.hour * 60 + local.minute
        offpeak = any(start <= minute < end for window in windows for start, end in _segments(window))
        if low_season:
            return "HCB" if offpeak else "HPB"
        return "HCH" if offpeak else "HPH"

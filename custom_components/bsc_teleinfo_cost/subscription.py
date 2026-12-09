"""Historical fixed charges, kept separate from energy and device accounting.

An interval records the monthly amounts and calendar actually used by the
ledger. Older ledgers have no such journal: their accumulated amount survives,
but it cannot establish a historical hourly distribution on its own.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, Overflow
import math
from typing import Any
from zoneinfo import ZoneInfo

ZERO = Decimal("0")
UTC = timezone.utc


def _date(value: str | None) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Subscription timestamps must be ISO strings")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Subscription timestamps must have a timezone")
    return result.astimezone(UTC)


def _aware(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timezone-aware dates required")
    return value.astimezone(UTC)


def _microseconds(start: datetime, end: datetime) -> int:
    duration = end - start
    return (duration.days * 86400 + duration.seconds) * 1_000_000 + duration.microseconds


def _amount(value: Any) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError("Invalid subscription amount")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as error:
        raise ValueError("Invalid subscription amount") from error
    if not amount.is_finite() or amount < ZERO:
        raise ValueError("Invalid subscription amount")
    return amount


def _zone(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Invalid subscription time zone")
    try:
        ZoneInfo(value)
    except (KeyError, ValueError) as error:
        raise ValueError("Invalid subscription time zone") from error
    return value


def month_fraction(start: datetime, end: datetime, timezone: str) -> Decimal:
    """Fraction of actual local calendar months, including leap years and DST."""
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("Timezone-aware dates required")
    if end.timestamp() <= start.timestamp():
        return ZERO
    tz = ZoneInfo(timezone)
    cursor = start.astimezone(tz)
    final = end.astimezone(tz)
    fraction = ZERO
    while cursor.timestamp() < final.timestamp():
        beginning = datetime(cursor.year, cursor.month, 1, tzinfo=tz)
        if cursor.month == 12:
            following = datetime(cursor.year + 1, 1, 1, tzinfo=tz)
        else:
            following = datetime(cursor.year, cursor.month + 1, 1, tzinfo=tz)
        stop = min(final.timestamp(), following.timestamp())
        seconds = Decimal(str(stop - cursor.timestamp()))
        month_seconds = Decimal(str(following.timestamp() - beginning.timestamp()))
        fraction += seconds / month_seconds
        cursor = following
    return fraction


def new_history(legacy_until: str | None = None) -> dict:
    """Start a journal, or anchor an old ledger without inventing its past."""
    _date(legacy_until)
    return {
        "version": 1,
        "true_start": None,
        "known_from": legacy_until,
        "recorded_until": legacy_until,
        "time_zone": None,
        "intervals": [],
    }


def restore_history(saved: Any, fixed_last_at: str | None) -> dict:
    """Validate the complete journal before the ledger may change or save it."""
    if not isinstance(saved, dict) or saved.get("version") != 1:
        raise ValueError("Unsupported subscription journal")
    try:
        first = _date(saved["known_from"])
        last = _date(saved["recorded_until"])
        true_start = _date(saved["true_start"])
        ledger_last = _date(fixed_last_at)
        intervals = saved["intervals"]
        zone = saved["time_zone"]
        if not isinstance(intervals, list) or last != ledger_last:
            raise ValueError("Subscription journal does not match the ledger")
        if zone is not None:
            _zone(zone)
        if first is None:
            if last is not None or true_start is not None or intervals or zone is not None:
                raise ValueError("Incomplete subscription journal")
        elif last is None or last < first or (true_start is not None and true_start != first):
            raise ValueError("Invalid subscription journal bounds")
        cursor = first
        for interval in intervals:
            if not isinstance(interval, dict):
                raise ValueError("Invalid subscription interval")
            start, end = _date(interval["start"]), _date(interval["end"])
            if start is None or end is None or start != cursor or end <= start:
                raise ValueError("Subscription intervals must be contiguous and ordered")
            _zone(interval["time_zone"])
            _amount(interval["monthly_htt"])
            _amount(interval["monthly_ttc"])
            cursor = end
        if cursor != last or (intervals and zone is None):
            raise ValueError("Incomplete subscription journal")
    except (KeyError, TypeError) as error:
        raise ValueError("Incomplete subscription journal") from error
    return deepcopy(saved)


def record_accrual(
    history: dict,
    previous: datetime | None,
    at: datetime,
    time_zone: str,
    monthly_htt: Decimal,
    monthly_ttc: Decimal,
) -> None:
    """Document an accrual using its old rates; coalesce unchanged intervals."""
    end = _aware(at)
    zone = _zone(time_zone)
    rates = {"monthly_htt": str(_amount(monthly_htt)), "monthly_ttc": str(_amount(monthly_ttc))}
    if previous is None:
        # This timestamp is independent of the age of the first TIC reading.
        history["true_start"] = at.isoformat()
        history["known_from"] = at.isoformat()
    else:
        start = _aware(previous)
        if end < start:
            return
        if _date(history["recorded_until"]) != start:
            raise ValueError("Subscription journal is not aligned with the ledger")
        if end > start:
            intervals = history["intervals"]
            last = intervals[-1] if intervals else None
            if (
                last is not None
                and _date(last["end"]) == start
                and last["time_zone"] == zone
                and _amount(last["monthly_htt"]) == monthly_htt
                and _amount(last["monthly_ttc"]) == monthly_ttc
            ):
                last["end"] = at.isoformat()
            else:
                intervals.append({"start": previous.isoformat(), "end": at.isoformat(), "time_zone": zone, **rates})
    history["recorded_until"] = at.isoformat()
    history["time_zone"] = zone


def query_snapshot(history: dict, monthly_htt: Decimal, monthly_ttc: Decimal) -> dict:
    """Copy the journal and its known current rate for a read-only query."""
    result = deepcopy(history)
    result["open_tail"] = (
        {
            "start": history["recorded_until"],
            "time_zone": history["time_zone"],
            "monthly_htt": str(monthly_htt),
            "monthly_ttc": str(monthly_ttc),
        }
        if history["recorded_until"] is not None and history["time_zone"] is not None
        else None
    )
    return result


def calculate_subscription(snapshot: dict | None, start: datetime, end: datetime, now: datetime) -> dict:
    """Prorate known historical charges, never extrapolating beyond ``now``.

    ``subscription_cost`` is the known subtotal when coverage is partial, and
    null when no tracked time is known. Future time is excluded from coverage's
    expected seconds; the caller separately describes pending chart periods.
    """
    start, end, now = _aware(start), _aware(end), _aware(now)
    if end <= start:
        raise ValueError("Subscription ranges must have a positive duration")
    stop = min(end, now)
    expected_us = max(0, _microseconds(start, stop))
    expected = expected_us / 1_000_000
    coverage = {
        "expected_seconds": expected,
        "known_seconds": 0.0,
        "missing_seconds": 0.0,
        "not_tracked_seconds": 0.0,
    }
    if expected == 0:
        return {"subscription_cost": None, "subscription_status": "future", "subscription_coverage": coverage}
    if snapshot is None:
        coverage["missing_seconds"] = expected
        return {"subscription_cost": None, "subscription_status": "missing_data", "subscription_coverage": coverage}

    # This also protects direct pure-module callers from overlapping intervals.
    restore_history(snapshot, snapshot.get("recorded_until"))
    true_start = _date(snapshot["true_start"])
    not_tracked_us = 0
    if true_start is not None and true_start > start:
        not_tracked_us = max(0, _microseconds(start, min(stop, true_start)))
        coverage["not_tracked_seconds"] = not_tracked_us / 1_000_000

    intervals = list(snapshot["intervals"])
    tail = snapshot.get("open_tail")
    if tail is not None:
        tail_start = _date(tail["start"])
        if tail_start is None or tail_start != _date(snapshot["recorded_until"]):
            raise ValueError("Subscription tail does not match the journal")
        _zone(tail["time_zone"])
        _amount(tail["monthly_htt"])
        _amount(tail["monthly_ttc"])
        if tail_start < stop:
            intervals.append({**tail, "end": stop.isoformat()})

    cost = ZERO
    known_us = 0
    unsupported_amount = False
    for interval in intervals:
        interval_start, interval_end = _date(interval["start"]), _date(interval["end"])
        assert interval_start is not None and interval_end is not None
        overlap_start, overlap_end = max(start, interval_start), min(stop, interval_end)
        if overlap_end <= overlap_start:
            continue
        known_us += _microseconds(overlap_start, overlap_end)
        if not unsupported_amount:
            try:
                cost += month_fraction(overlap_start, overlap_end, interval["time_zone"]) * _amount(interval["monthly_ttc"])
            except (Overflow, InvalidOperation):
                unsupported_amount = True

    amount: float | None = float(cost) if known_us and not unsupported_amount else None
    if unsupported_amount or amount is not None and not math.isfinite(amount):
        # A finite Decimal can exceed JSON/JavaScript's monetary range. Such a
        # value is unavailable, rather than Infinity or a fabricated zero.
        known_us, amount = 0, None
    coverage["known_seconds"] = known_us / 1_000_000
    coverage["missing_seconds"] = max(0, expected_us - known_us - not_tracked_us) / 1_000_000
    if known_us > 0:
        status = "ok" if known_us == expected_us else "partial"
    elif not_tracked_us == expected_us:
        status, amount = "not_tracked", None
    else:
        status, amount = "missing_data", None
    return {"subscription_cost": amount, "subscription_status": status, "subscription_coverage": coverage}

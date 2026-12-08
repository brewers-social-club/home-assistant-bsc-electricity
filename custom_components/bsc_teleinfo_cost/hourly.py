"""Pure hourly analysis of recorded cumulative meters.

Each observed increment belongs wholly to the :06 hour with the longest
overlap with its measurement interval. Ties belong to the later hour. This is
an explicit temporal allocation rule, never interpolation or a billing ledger.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import math
from typing import Any
from zoneinfo import ZoneInfo

from .tariff_calendar import TariffCalendar


TIME_ZONE = "Europe/Paris"
OFFSET_MINUTES = 6
ALLOCATION_METHOD = "dominant_overlap"
HOUR_SECONDS = 3600
OFFSET_SECONDS = OFFSET_MINUTES * 60
PARIS = ZoneInfo(TIME_ZONE)
UTC = timezone.utc
ZERO = Decimal("0")
PERIODS = {"HPH", "HCH", "HPB", "HCB"}


def day_bounds(day: str) -> tuple[datetime, datetime]:
    """Return the Paris :06 tariff-day limits, as aware UTC datetimes."""
    parsed = date.fromisoformat(day)
    if parsed.isoformat() != day:
        raise ValueError("An ISO YYYY-MM-DD date is required")
    return (
        datetime.combine(parsed, time(0, OFFSET_MINUTES), PARIS).astimezone(UTC),
        datetime.combine(parsed + timedelta(days=1), time(0, OFFSET_MINUTES), PARIS).astimezone(UTC),
    )


def hour_windows(day: str, now: datetime) -> list[tuple[datetime, datetime]]:
    """Only complete, elapsed 3600-second hours; DST days have 23 or 25."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("A timezone-aware current time is required")
    start, stop = day_bounds(day)
    limit = min(stop.timestamp(), now.timestamp())
    windows = []
    while start.timestamp() + HOUR_SECONDS <= limit:
        end = start + timedelta(seconds=HOUR_SECONDS)
        windows.append((start, end))
        start = end
    return windows


def dominant_window(start: float, end: float) -> tuple[float, float, float]:
    """Find the globally winning hour without clipping to the requested day.

    At most three candidates are needed, even for a long reporting outage:
    the first partial hour, the last partial hour and the latest full hour.
    """
    if not math.isfinite(start) or not math.isfinite(end) or end <= start:
        raise ValueError("The measurement interval must be finite and increasing")
    first = math.floor((start - OFFSET_SECONDS) / HOUR_SECONDS)
    last = math.ceil((end - OFFSET_SECONDS) / HOUR_SECONDS) - 1
    candidates = {first, last}
    if last - first > 1:
        candidates.add(last - 1)
    overlap, winner = max(
        (
            min(end, OFFSET_SECONDS + (index + 1) * HOUR_SECONDS)
            - max(start, OFFSET_SECONDS + index * HOUR_SECONDS),
            OFFSET_SECONDS + index * HOUR_SECONDS,
        )
        for index in candidates
    )
    return float(winner), float(winner + HOUR_SECONDS), float(overlap)


@dataclass(frozen=True)
class _Sample:
    at: float
    state: Any
    unit: Any
    synthetic: bool = False


class _Series:
    def __init__(self, raw: list[dict[str, Any]], now: float):
        # A real sample takes precedence over a synthetic snapshot at the same
        # timestamp. Latest input wins when Recorder contains a correction.
        indexed: dict[float, _Sample] = {}
        for item in raw:
            try:
                if isinstance(item.get("at"), bool):
                    continue
                at = float(item["at"])
            except (TypeError, ValueError, KeyError):
                continue
            if not math.isfinite(at) or at > now:
                continue
            sample = _Sample(at, item.get("state"), item.get("unit"), bool(item.get("synthetic", False)))
            previous = indexed.get(at)
            if previous is None or previous.synthetic or not sample.synthetic:
                indexed[at] = sample
        self.samples = sorted(indexed.values(), key=lambda sample: sample.at)
        self.times = [sample.at for sample in self.samples]


def _number(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value).strip())
        if result.is_finite() and result >= ZERO and math.isfinite(float(result)):
            return result
    except (ValueError, TypeError, InvalidOperation, OverflowError):
        pass
    return None


def _value(sample: _Sample, kind: str) -> tuple[Any, str | None]:
    if kind == "period":
        value = str(sample.state).strip().upper()
        return (value, None) if value in PERIODS else (None, "missing_data")
    factors = {
        "energy": {"Wh": Decimal("0.001"), "kWh": Decimal("1"), "MWh": Decimal("1000")},
        "cost": {"EUR": Decimal("1"), "€": Decimal("1")},
        "price": {"EUR/kWh": Decimal("1"), "€/kWh": Decimal("1")},
    }[kind]
    factor = factors.get(str(sample.unit).strip())
    if factor is None:
        return None, "invalid_unit"
    number = _number(sample.state)
    return (None, "missing_data") if number is None else (number * factor, None)


def _constant(series: _Series, start: float, end: float, kind: str) -> tuple[Any, str | None]:
    """Period/price are right-continuous states, including their prior state."""
    index = bisect_right(series.times, start) - 1
    if index < 0:
        return None, "missing_data"
    initial, error = _value(series.samples[index], kind)
    if error:
        return None, error
    for sample in series.samples[index + 1:]:
        if sample.at >= end:
            break
        value, error = _value(sample, kind)
        if error:
            return None, error
        if value != initial:
            return None, "mixed_tariff"
    return initial, None


@dataclass
class _CounterHour:
    value: Decimal = ZERO
    covered_seconds: float = 0
    errors: set[str] = field(default_factory=set)
    assigned_intervals: int = 0
    crossing_intervals: int = 0
    cross_tariff_intervals: int = 0
    max_interval_seconds: float = 0
    max_boundary_distance_seconds: float = 0
    time_allocation_affected: bool = False

    @property
    def status(self) -> str:
        for error in ("counter_reset", "invalid_unit", "missing_data"):
            if error in self.errors:
                return error
        if self.covered_seconds < HOUR_SECONDS - 0.000001:
            return "missing_data"
        return "ok"


def _counter_hours(
    series: _Series,
    starts: list[float],
    kind: str,
    period: _Series,
    price: _Series,
    calendar: TariffCalendar | None = None,
    tariff_prices: dict[str, _Series] | None = None,
) -> dict[float, _CounterHour]:
    result = {start: _CounterHour() for start in starts}
    # Recorder's start snapshot has no genuine measurement timestamp and must
    # never manufacture a measurement interval or turn an incomplete hour zero.
    samples = [sample for sample in series.samples if not sample.synthetic]
    for previous, current in zip(samples, samples[1:]):
        first, error_first = _value(previous, kind)
        last, error_last = _value(current, kind)
        errors = {error for error in (error_first, error_last) if error}
        if not errors and last < first:
            errors.add("counter_reset")
        left = max(0, bisect_right(starts, previous.at) - 1)
        for start in starts[left:]:
            if start >= current.at:
                break
            overlap = min(current.at, start + HOUR_SECONDS) - max(previous.at, start)
            if overlap <= 0:
                continue
            slot = result[start]
            slot.max_interval_seconds = max(slot.max_interval_seconds, current.at - previous.at)
            if errors:
                slot.errors.update(errors)
            else:
                slot.covered_seconds += overlap
                if last > first and (previous.at < start or current.at > start + HOUR_SECONDS):
                    slot.time_allocation_affected = True
        if errors:
            continue
        winner, stop, overlap = dominant_window(previous.at, current.at)
        if winner not in result:
            # A measurement spanning midnight or an unfinished hour must not
            # be reassigned to the nearest visible/completed hour.
            continue
        slot = result[winner]
        delta = last - first
        slot.value += delta
        slot.assigned_intervals += 1
        span = current.at - previous.at
        slot.max_interval_seconds = max(slot.max_interval_seconds, span)
        distance = max(max(0, winner - previous.at), max(0, current.at - stop))
        slot.max_boundary_distance_seconds = max(slot.max_boundary_distance_seconds, distance)
        if delta and overlap < span:
            slot.crossing_intervals += 1
            _, _, period_error, price_error = _tariff(
                previous.at, current.at, period, price, calendar, tariff_prices or {}
            )
            if period_error == "mixed_tariff" or price_error == "mixed_tariff":
                slot.cross_tariff_intervals += 1
    return result


def _hierarchy(devices: list[dict[str, Any]]) -> tuple[dict[str, list[str]], set[str], list[str]]:
    ids = {device["id"] for device in devices}
    parents = {device["id"]: device.get("parent_id") for device in devices}
    children = {entity_id: [] for entity_id in ids}
    invalid: set[str] = set()
    warnings = []
    seen = set()
    for device in devices:
        entity_id = device["id"]
        if entity_id in seen:
            invalid.add(entity_id)
        seen.add(entity_id)
        parent = device.get("parent_id")
        if parent in ids:
            children[parent].append(entity_id)
        elif parent:
            warnings.append(f"{device.get('name', entity_id)} : le compteur parent n'est pas sélectionné ; l'équipement est affiché seul.")
        path = []
        cursor = entity_id
        while cursor in ids:
            if cursor in path:
                invalid.update(path[path.index(cursor):])
                break
            path.append(cursor)
            cursor = parents.get(cursor)
    if invalid:
        warnings.append("La hiérarchie des équipements contient un doublon ou une boucle ; les contributions concernées sont indisponibles.")
    return children, invalid, warnings


def _quality(slots: list[_CounterHour]) -> dict[str, Any]:
    return {
        "allocation_method": ALLOCATION_METHOD,
        "approximate_time_allocation": any(slot.time_allocation_affected for slot in slots),
        "allocated_cross_boundary_count": sum(slot.crossing_intervals for slot in slots),
        "cross_boundary_intervals": sum(slot.crossing_intervals for slot in slots),
        "cross_tariff_intervals": sum(slot.cross_tariff_intervals for slot in slots),
        "max_interval_seconds": max((slot.max_interval_seconds for slot in slots), default=0),
        "max_gap_seconds": max((slot.max_interval_seconds for slot in slots), default=0),
        "max_boundary_distance_seconds": max((slot.max_boundary_distance_seconds for slot in slots), default=0),
    }


def _calendar_period(calendar: TariffCalendar, start: float, end: float) -> tuple[str | None, str | None]:
    """Check real elapsed minutes plus the end's left limit for tariff changes."""
    initial = calendar.period_at(datetime.fromtimestamp(start, UTC))
    cursor = start + 60
    while cursor < end:
        if calendar.period_at(datetime.fromtimestamp(cursor, UTC)) != initial:
            return None, "mixed_tariff"
        cursor += 60
    if calendar.period_at(datetime.fromtimestamp(end - 0.000001, UTC)) != initial:
        return None, "mixed_tariff"
    return initial, None


def _tariff(
    start: float,
    end: float,
    period: _Series,
    price: _Series,
    calendar: TariffCalendar | None,
    tariff_prices: dict[str, _Series],
) -> tuple[str | None, Decimal | None, str | None, str | None]:
    if calendar is None:
        label, label_error = _constant(period, start, end, "period")
        value, value_error = _constant(price, start, end, "price")
        return label, value, label_error, value_error
    label, label_error = _calendar_period(calendar, start, end)
    if label_error:
        return None, None, label_error, None
    value, value_error = _constant(tariff_prices[label], start, end, "price")
    return label, value, None, value_error


def analyze_day(
    day: str,
    now: datetime,
    streams: dict[str, list[dict[str, Any]]],
    devices: list[dict[str, Any]],
    allocation_method: str = ALLOCATION_METHOD,
    calendar_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build closed-hour costs without changing existing cumulative accounting."""
    if allocation_method != ALLOCATION_METHOD:
        raise ValueError("Only the explicitly selected dominant_overlap allocation is supported")
    calendar = TariffCalendar.from_config(calendar_config) if calendar_config is not None else None
    windows = hour_windows(day, now)
    starts = [start.timestamp() for start, _ in windows]
    series = {key: _Series(value, now.timestamp()) for key, value in streams.items()}
    empty = _Series([], now.timestamp())
    period_series = series.get("period", empty)
    price_series = series.get("price", empty)
    tariff_prices = {period: series.get(f"price_{period.lower()}", empty) for period in PERIODS}
    counters = {
        key: _counter_hours(series.get(key, empty), starts, kind, period_series, price_series, calendar, tariff_prices)
        for key, kind in (
            ("total_cost", "cost"),
            ("total_energy", "energy"),
            *((f"device:{device['id']}", "energy") for device in devices),
        )
    }
    children, invalid_hierarchy, warnings = _hierarchy(devices)
    hours = []
    for start_dt, end_dt in windows:
        start, end = start_dt.timestamp(), end_dt.timestamp()
        period, price, period_error, price_error = _tariff(
            start, end, period_series, price_series, calendar, tariff_prices
        )
        total_cost = counters["total_cost"][start]
        total_energy = counters["total_energy"][start]
        statuses = [period_error, price_error, total_cost.status, total_energy.status]
        status = next((error for error in ("mixed_tariff", "counter_reset", "invalid_unit", "missing_data") if error in statuses), "ok")
        hour = {
            "start": start_dt.astimezone(PARIS).isoformat(),
            "end": end_dt.astimezone(PARIS).isoformat(),
            "period": period,
            "unit_price": float(price) if price is not None else None,
            "status": status,
            "total_energy_kwh": float(total_energy.value) if status == "ok" else None,
            "total_cost": float(total_cost.value) if status == "ok" else None,
            "devices": [],
            "unallocated_energy_kwh": None,
            "unallocated_cost": None,
            "breakdown_status": "unavailable" if status != "ok" else "ok",
            "quality": _quality([total_cost, total_energy]),
            "issues": [],
        }
        raw_devices = {device["id"]: counters[f"device:{device['id']}"][start] for device in devices}
        known_energy = ZERO
        known_cost = ZERO
        for device in devices:
            entity_id = device["id"]
            raw = raw_devices[entity_id]
            device_status = raw.status
            energy = raw.value if device_status == "ok" else None
            if entity_id in invalid_hierarchy:
                device_status, energy = "invalid_hierarchy", None
            elif any(raw_devices[child].status != "ok" or child in invalid_hierarchy for child in children[entity_id]):
                device_status, energy = "missing_child", None
            elif energy is not None:
                energy -= sum((raw_devices[child].value for child in children[entity_id]), ZERO)
                if energy < ZERO:
                    device_status = "inconsistent"
            if period_error or price_error:
                device_status, energy = period_error or price_error, None
            cost = energy * price if energy is not None and price is not None else None
            hour["devices"].append({
                "id": entity_id,
                "name": device.get("name", entity_id),
                "parent_id": device.get("parent_id"),
                "status": device_status,
                "energy_kwh": float(energy) if energy is not None else None,
                "cost": float(cost) if cost is not None else None,
                "quality": _quality([raw]),
            })
            if device_status == "ok" and energy is not None and cost is not None:
                known_energy += energy
                known_cost += cost
            elif hour["breakdown_status"] == "ok":
                hour["breakdown_status"] = "incomplete"
            if device_status in {"inconsistent", "invalid_hierarchy"}:
                hour["breakdown_status"] = "inconsistent"
        if status == "ok":
            remaining_energy = total_energy.value - known_energy
            remaining_cost = total_cost.value - known_cost
            hour["unallocated_energy_kwh"] = float(remaining_energy)
            hour["unallocated_cost"] = float(remaining_cost)
            if remaining_energy < ZERO or remaining_cost < ZERO:
                hour["breakdown_status"] = "inconsistent"
                hour["issues"].append("Les équipements dépassent le total général ; l'écart de mesure est conservé sans recalage.")
        if hour["quality"]["cross_tariff_intervals"]:
            hour["issues"].append("Des relevés traversent un changement de tarif : leur montant mesuré est affecté à l'heure majoritaire.")
        if hour["quality"]["max_interval_seconds"] > HOUR_SECONDS:
            hour["issues"].append("Des relevés sont espacés de plus d'une heure ; leur consommation est regroupée dans l'heure majoritaire.")
        hours.append(hour)
    valid_hours = [hour for hour in hours if hour["status"] == "ok"]
    return {
        "hours": hours,
        "summary": {
            "completed_hours": len(hours),
            "displayed_hours": len(valid_hours),
            "total_cost": float(sum((Decimal(str(hour["total_cost"])) for hour in valid_hours), ZERO)) if valid_hours else None,
            "total_energy_kwh": float(sum((Decimal(str(hour["total_energy_kwh"])) for hour in valid_hours), ZERO)) if valid_hours else None,
        },
        "warnings": warnings,
    }

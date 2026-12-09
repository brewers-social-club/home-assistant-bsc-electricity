"""Project selected equipment and aggregate already-valued tariff hours.

Historical amounts are summed, never repriced. Tariff days run from 00:06 to
the following 00:06 in Europe/Paris; missing and future hours are not zero.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date as Date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import math
from typing import Any

from .hourly import PARIS, day_bounds
from .subscription import calculate_subscription


ZERO = Decimal("0")
HOUR = 3600
PERIODS = {"HPH", "HCH", "HPB", "HCB"}
_RECONCILIATION_ISSUE = "Les équipements dépassent le total général ; l'écart de mesure est conservé sans recalage."


def _number(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
        if result.is_finite() and math.isfinite(float(result)):
            return result
    except (TypeError, ValueError, InvalidOperation, OverflowError):
        pass
    return None


def _float(value: Decimal | None) -> float | None:
    if value is None:
        return None
    converted = float(value)
    return converted if math.isfinite(converted) else None


def _devices(devices: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], set[str]]:
    result = []
    seen = set()
    duplicates = set()
    for item in devices:
        entity_id = item["id"]
        if entity_id in seen:
            duplicates.add(entity_id)
            continue
        seen.add(entity_id)
        result.append({
            "id": entity_id,
            "name": item.get("name") or entity_id,
            "parent_id": item.get("parent_id"),
        })
    for item in result:
        if item["parent_id"] not in seen:
            # An unselected or unreadable parent is not part of this view.
            item["parent_id"] = None
    return result, duplicates


def _hierarchy(devices: list[dict[str, Any]], invalid: set[str]) -> dict[str, list[str]]:
    parents = {device["id"]: device.get("parent_id") for device in devices}
    children = {entity_id: [] for entity_id in parents}
    for entity_id, parent in parents.items():
        if parent in parents:
            children[parent].append(entity_id)
        visited = []
        cursor = entity_id
        while cursor in parents:
            if cursor in visited:
                invalid.update(visited[visited.index(cursor):])
                break
            visited.append(cursor)
            cursor = parents[cursor]
    return children


def _valid_total(hour: dict[str, Any]) -> bool:
    cost = _number(hour.get("total_cost"))
    energy = _number(hour.get("total_energy_kwh"))
    return hour.get("status") == "ok" and cost is not None and energy is not None and cost >= ZERO and energy >= ZERO


def project_hours(hours: list[dict[str, Any]], devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply current requested hierarchy to archived INCLUSIVE equipment rows.

    Selection and permission checks happen before this function. Unselected
    device rows are removed; their use remains part of the general remainder.
    Neither archived hours nor the requested metadata are mutated.
    """
    selected, invalid = _devices(devices)
    children = _hierarchy(selected, invalid)
    result = []
    for original in hours:
        hour = deepcopy(original)
        archived: dict[str, dict[str, Any]] = {}
        conflicting = set()
        for row in original.get("devices", []):
            entity_id = row.get("id")
            if entity_id in archived and archived[entity_id] != row:
                conflicting.add(entity_id)
            else:
                archived[entity_id] = row
        raw = {}
        for device in selected:
            entity_id = device["id"]
            row = archived.get(entity_id, {})
            energy, cost = _number(row.get("energy_kwh")), _number(row.get("cost"))
            status = row.get("status", "missing_data")
            if entity_id in invalid or entity_id in conflicting:
                status, energy, cost = "invalid_hierarchy", None, None
            elif status == "ok" and (energy is None or cost is None):
                status, energy, cost = "missing_data", None, None
            elif status == "ok" and (energy < ZERO or cost < ZERO):
                status = "inconsistent"
            elif status not in {"ok", "inconsistent"}:
                energy, cost = None, None
            raw[entity_id] = (status, energy, cost, row)

        hour["devices"] = []
        # Archived collection deliberately used no hierarchy; its old remainder
        # and reconciliation flag therefore cannot be reused after projection.
        hour["issues"] = [
            issue for issue in hour.get("issues", [])
            if issue != _RECONCILIATION_ISSUE
        ]
        hour["breakdown_status"] = "ok" if _valid_total(hour) else "unavailable"
        known_energy = ZERO
        known_cost = ZERO
        for device in selected:
            entity_id = device["id"]
            status, energy, cost, archived_row = raw[entity_id]
            if status == "ok" and any(raw[child][0] != "ok" for child in children[entity_id]):
                status, energy, cost = "missing_child", None, None
            elif status == "ok":
                energy -= sum((raw[child][1] for child in children[entity_id]), ZERO)
                cost -= sum((raw[child][2] for child in children[entity_id]), ZERO)
                if energy < ZERO or cost < ZERO:
                    status = "inconsistent"
            row = {
                **device,
                "status": status,
                "energy_kwh": _float(energy),
                "cost": _float(cost),
                "quality": deepcopy(archived_row.get("quality", {})),
            }
            hour["devices"].append(row)
            if status == "ok":
                known_energy += energy
                known_cost += cost
            elif status in {"inconsistent", "invalid_hierarchy"}:
                hour["breakdown_status"] = "inconsistent"
            elif hour["breakdown_status"] == "ok":
                hour["breakdown_status"] = "incomplete"
        if _valid_total(hour):
            remaining_energy = _number(hour["total_energy_kwh"]) - known_energy
            remaining_cost = _number(hour["total_cost"]) - known_cost
            hour["unallocated_energy_kwh"] = _float(remaining_energy)
            hour["unallocated_cost"] = _float(remaining_cost)
            if remaining_energy < ZERO or remaining_cost < ZERO:
                hour["breakdown_status"] = "inconsistent"
                hour["issues"].append(_RECONCILIATION_ISSUE)
        else:
            hour["unallocated_energy_kwh"] = None
            hour["unallocated_cost"] = None
        result.append(hour)
    return result


def _date(value: str) -> Date:
    parsed = Date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("An ISO YYYY-MM-DD date is required")
    return parsed


def _next_month(day: Date) -> Date:
    return Date(day.year + 1, 1, 1) if day.month == 12 else Date(day.year, day.month + 1, 1)


def scope_dates(aggregation: str, date: str) -> tuple[str, str]:
    """First inclusive and last exclusive ISO tariff-day for archive queries."""
    day = _date(date)
    if aggregation == "hour":
        beginning, ending = day, day + timedelta(days=1)
    elif aggregation == "day":
        beginning = day.replace(day=1)
        ending = _next_month(beginning)
    elif aggregation == "month":
        beginning, ending = Date(day.year, 1, 1), Date(day.year + 1, 1, 1)
    else:
        raise ValueError("Aggregation must be hour, day or month")
    return beginning.isoformat(), ending.isoformat()


def _stamp(value: Any) -> float:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Hour timestamps require an explicit timezone")
    return parsed.timestamp()


def _local(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).astimezone(PARIS).isoformat()


def _coverage(expected: int, completed: int, counted: int) -> dict[str, int]:
    return {
        "expected_hours": expected,
        "completed_hours": completed,
        "counted_hours": counted,
        "missing_hours": completed - counted,
        "pending_hours": expected - completed,
    }


def _status(coverage: dict[str, int], *, future: bool) -> str:
    if future:
        return "future"
    if not coverage["counted_hours"] and coverage["completed_hours"]:
        return "missing_data"
    if coverage["missing_hours"] or coverage["pending_hours"]:
        return "partial"
    return "ok"


def _gap(start: float, status: str = "missing_data") -> dict[str, Any]:
    return {
        "start": _local(start), "end": _local(start + HOUR),
        "period": None, "unit_price": None, "status": status,
        "total_cost": None, "total_energy_kwh": None,
        "devices": [], "unallocated_cost": None, "unallocated_energy_kwh": None,
        "breakdown_status": "unavailable", "quality": {}, "issues": [],
    }


def _sum(rows: list[dict[str, Any]], key: str) -> float | None:
    values = [number for row in rows if (number := _number(row.get(key))) is not None]
    return _float(sum(values, ZERO)) if values else None


def _quality(rows: list[dict[str, Any]]) -> dict[str, Any]:
    quality = [row.get("quality", {}) for row in rows]
    return {
        "allocation_method": "dominant_overlap",
        "approximate_time_allocation": any(item.get("approximate_time_allocation", False) for item in quality),
        "allocated_cross_boundary_count": sum(item.get("allocated_cross_boundary_count", 0) for item in quality),
        "cross_tariff_intervals": sum(item.get("cross_tariff_intervals", 0) for item in quality),
        "max_gap_seconds": max((item.get("max_gap_seconds", 0) for item in quality), default=0),
    }


def _group(
    start: float, end: float, now: float, rows: list[dict[str, Any]], devices: list[dict[str, Any]],
) -> dict[str, Any]:
    expected = round((end - start) / HOUR)
    completed = max(0, min(expected, math.floor((now - start) / HOUR)))
    valid = [row for row in rows if _valid_total(row)]
    coverage = _coverage(expected, completed, len(valid))
    future = now < start
    result = {
        "start": _local(start), "end": _local(end),
        "period": None, "unit_price": None,
        "status": _status(coverage, future=future),
        "in_progress": start <= now < end,
        "is_closed": end <= now,
        "coverage": coverage,
        "total_cost": _sum(valid, "total_cost"),
        "total_energy_kwh": _sum(valid, "total_energy_kwh"),
        "devices": [],
        "unallocated_cost": _sum(valid, "unallocated_cost"),
        "unallocated_energy_kwh": _sum(valid, "unallocated_energy_kwh"),
        "breakdown_status": "ok" if valid else "unavailable",
        "quality": _quality(valid),
        "tariff_totals": {},
        "issues": list(dict.fromkeys(issue for row in rows for issue in row.get("issues", []))),
    }
    by_device = [{row.get("id"): row for row in hour.get("devices", [])} for hour in valid]
    for device in devices:
        entries = [mapping.get(device["id"], {}) for mapping in by_device]
        numeric = [
            row for row in entries
            if row.get("status") in {"ok", "inconsistent"}
            and _number(row.get("cost")) is not None
            and _number(row.get("energy_kwh")) is not None
        ]
        known = [row for row in numeric if row["status"] == "ok"]
        inconsistent = sum(row.get("status") in {"inconsistent", "invalid_hierarchy"} for row in entries)
        own_coverage = _coverage(expected, completed, len(known))
        result["devices"].append({
            **device,
            "status": "inconsistent" if inconsistent else _status(own_coverage, future=future),
            "energy_kwh": _sum(numeric, "energy_kwh"),
            "cost": _sum(numeric, "cost"),
            "known_energy_kwh": _sum(known, "energy_kwh"),
            "known_cost": _sum(known, "cost"),
            "coverage": own_coverage,
            "inconsistent_hours": inconsistent,
        })
        if inconsistent:
            result["breakdown_status"] = "inconsistent"
        elif len(known) < len(valid) and result["breakdown_status"] == "ok":
            result["breakdown_status"] = "incomplete"
    for row in valid:
        if row.get("breakdown_status") == "inconsistent":
            result["breakdown_status"] = "inconsistent"
        elif row.get("breakdown_status") != "ok" and result["breakdown_status"] == "ok":
            result["breakdown_status"] = "incomplete"
        remainder = _number(row.get("unallocated_cost"))
        energy_remainder = _number(row.get("unallocated_energy_kwh"))
        if (remainder is not None and remainder < ZERO) or (energy_remainder is not None and energy_remainder < ZERO):
            result["breakdown_status"] = "inconsistent"
        elif (remainder is None or energy_remainder is None) and result["breakdown_status"] == "ok":
            result["breakdown_status"] = "incomplete"
    for period in sorted(PERIODS):
        matching = [row for row in valid if row.get("period") == period]
        if matching:
            result["tariff_totals"][period] = {
                "cost": _sum(matching, "total_cost"),
                "energy_kwh": _sum(matching, "total_energy_kwh"),
                "counted_hours": len(matching),
            }
    return result


def aggregate_hours(
    aggregation: str,
    date: str,
    now: datetime,
    hours: list[dict[str, Any]],
    devices: list[dict[str, Any]],
) -> dict[str, Any]:
    """Sum projected, exclusive hourly rows into hour/day/month views.

    ``day`` selects the date's month; ``month`` selects its year. Identical
    repeated hours are counted once, conflicting ones remain explicit gaps.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("A timezone-aware current time is required")
    first, last = scope_dates(aggregation, date)
    beginning = day_bounds(first)[0].timestamp()
    ending = day_bounds(last)[0].timestamp()
    now_ts = now.timestamp()
    selected, _ = _devices(devices)
    selected_ids = {device["id"] for device in selected}
    expected = set(range(round(beginning), round(ending), HOUR))
    indexed: dict[float, dict[str, Any]] = {}
    conflicts = set()
    warnings = []
    for original in hours:
        try:
            start, end = _stamp(original["start"]), _stamp(original["end"])
        except (ValueError, TypeError, KeyError, OverflowError):
            warnings.append("Un enregistrement horaire possède des dates invalides et a été ignoré.")
            continue
        if start not in expected or end > now_ts:
            continue
        row = deepcopy(original)
        row["devices"] = [item for item in row.get("devices", []) if item.get("id") in selected_ids]
        if end - start != HOUR:
            row = _gap(start, "invalid_data")
            warnings.append("Un enregistrement ne couvre pas une heure complète et reste indisponible.")
        elif row.get("status") == "ok" and not _valid_total(row):
            row = _gap(start, "invalid_data")
            warnings.append("Un montant horaire invalide reste indisponible.")
        if start in indexed and indexed[start] != row:
            conflicts.add(start)
        else:
            indexed[start] = row
    if conflicts:
        warnings.append(f"{len(conflicts)} heure(s) présentent des enregistrements contradictoires et restent indisponibles.")
    rows = []
    for start in sorted(expected):
        if start + HOUR > now_ts:
            continue
        row = _gap(start, "conflicting_data") if start in conflicts else indexed.get(start, _gap(start))
        rows.append(row)

    summary = _group(beginning, ending, now_ts, rows, selected)
    summary["completed_hours"] = summary["coverage"]["completed_hours"]
    summary["displayed_hours"] = summary["coverage"]["counted_hours"]
    if aggregation == "hour":
        buckets = []
        for original in rows:
            row = deepcopy(original)
            row["coverage"] = _coverage(1, 1, int(_valid_total(row)))
            row["in_progress"], row["is_closed"] = False, True
            row["id"] = row["start"]
            row["label"] = datetime.fromisoformat(row["start"]).strftime("%H:%M")
            for device in row.get("devices", []):
                counted = (
                    _valid_total(row) and device.get("status") == "ok"
                    and _number(device.get("cost")) is not None
                    and _number(device.get("energy_kwh")) is not None
                )
                device["coverage"] = _coverage(1, 1, int(counted))
            buckets.append(row)
    else:
        buckets = []
        cursor = _date(first)
        stop = _date(last)
        while cursor < stop:
            following = cursor + timedelta(days=1) if aggregation == "day" else _next_month(cursor)
            start = day_bounds(cursor.isoformat())[0].timestamp()
            end = day_bounds(following.isoformat())[0].timestamp()
            selected_rows = [row for row in rows if start <= _stamp(row["start"]) < end]
            bucket = _group(start, end, now_ts, selected_rows, selected)
            bucket["id"] = cursor.isoformat() if aggregation == "day" else cursor.strftime("%Y-%m")
            bucket["label"] = cursor.strftime("%d/%m") if aggregation == "day" else cursor.strftime("%m/%Y")
            buckets.append(bucket)
            cursor = following
    return {
        "aggregation": aggregation,
        "buckets": buckets,
        "summary": summary,
        "warnings": list(dict.fromkeys(warnings)),
    }


def add_subscription_costs(
    analyzed: dict[str, Any], now: datetime, snapshot: dict[str, Any] | None,
) -> dict[str, Any]:
    """Add fixed fees without changing consumption, equipment or remainder.

    ``total_cost`` retains its original consumption-only API meaning. Both
    components expose their known subtotal; ``bill_status`` prevents a partial
    consumption or subscription history from masquerading as a complete bill.
    The common cutoff is the last completed :06 tariff hour, including DST.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("A timezone-aware current time is required")
    result = deepcopy(analyzed)
    summary = result["summary"]
    scope_start, scope_end = _stamp(summary["start"]), _stamp(summary["end"])
    now_ts = now.timestamp()
    closed_end = min(scope_end, scope_start + max(0, math.floor((now_ts - scope_start) / HOUR)) * HOUR)
    for row in [summary, *result["buckets"]]:
        start, end = _stamp(row["start"]), min(_stamp(row["end"]), closed_end)
        if end <= start:
            fixed = {
                "subscription_cost": None,
                "subscription_status": "future" if now_ts < start else "partial",
                "subscription_coverage": {
                    "expected_seconds": 0, "known_seconds": 0,
                    "missing_seconds": 0, "not_tracked_seconds": 0,
                },
            }
        else:
            fixed = calculate_subscription(
                snapshot, datetime.fromtimestamp(start, timezone.utc),
                datetime.fromtimestamp(end, timezone.utc), now,
            )
        row.update(fixed)
        consumption = _number(row.get("total_cost"))
        subscription = _number(row.get("subscription_cost"))
        known = [value for value in (consumption, subscription) if value is not None]
        row["bill_cost"] = _float(sum(known, ZERO)) if known else None
        if row.get("status") == "future":
            row["bill_status"] = "future"
        elif known and row["bill_cost"] is None:
            row["bill_status"] = "missing_data"
        elif not known:
            if fixed["subscription_status"] == "not_tracked":
                row["bill_status"] = "not_tracked"
            else:
                row["bill_status"] = "partial" if row.get("in_progress") else "missing_data"
        elif row.get("status") == "ok" and fixed["subscription_status"] == "ok":
            row["bill_status"] = "ok"
        else:
            row["bill_status"] = "partial"
    tail = (snapshot or {}).get("open_tail") or {}
    result["subscription"] = {
        "available": snapshot is not None,
        "method": "calendar_month_seconds",
        "basis": "completed_hours",
        "time_zone": tail.get("time_zone"),
        "history_complete": bool((snapshot or {}).get("true_start")),
        "known_since": (snapshot or {}).get("known_from"),
        "tracking_started_at": (snapshot or {}).get("true_start"),
        "recorded_until": (snapshot or {}).get("recorded_until"),
        "counted_until": _local(closed_end) if closed_end > scope_start else None,
    }
    if snapshot is not None and not result["subscription"]["history_complete"]:
        if summary["subscription_coverage"]["missing_seconds"]:
            result["warnings"].append(
                "L'ancien cumul d'abonnement est conservé, mais sa répartition horaire n'était pas enregistrée. "
                "Seuls les intervalles d'abonnement historisés sont ajoutés au graphique ; le tarif actuel n'est pas appliqué rétroactivement."
            )
    return result

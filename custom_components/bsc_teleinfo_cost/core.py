"""Decimal accounting independent of Home Assistant.

Sources are four lifetime distributor registers, explicitly mapped by the user.
No calendar, tariff order, historic meter total or apparent power is guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re
from typing import Any
from zoneinfo import ZoneInfo

from .const import DEFAULTS, PERIODS

ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")


def decimal_value(value: Any) -> Decimal | None:
    """Only finite, nonnegative numbers are suitable for these contracts."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() and number >= ZERO else None


def parse_energy(state: Any, unit: str | None) -> Decimal | None:
    """Normalize a real energy register to kWh, without inferring missing units."""
    factors = {"Wh": Decimal("0.001"), "kWh": ONE, "MWh": Decimal("1000")}
    number = decimal_value(state)
    factor = factors.get(str(unit).strip())
    return None if number is None or factor is None else number * factor


def parse_power(state: Any, unit: str | None) -> Decimal | None:
    """Return real active power in kW. VA is deliberately not converted to W."""
    factor = {"W": Decimal("0.001"), "kW": ONE}.get(str(unit).strip())
    number = decimal_value(state)
    return None if number is None or factor is None else number * factor


def decode_period(raw: Any, format: str, index_map: dict[int, str]) -> str | None:
    """Decode the DISTRIBUTOR period; STGE is hex unless explicitly decimal.

    Enedis-MOP-CPT_002E: distributor bits 14-15, clock degraded bit 16.
    NTARF / bits 10-13 refer to the independent supplier calendar.
    """
    if raw is None:
        return None
    text = str(raw).strip().upper()
    if format == "label":
        return text if text in PERIODS else None
    try:
        if format == "stge_hex":
            if not re.fullmatch(r"(?:0X)?[0-9A-F]{1,8}", text):
                return None
            value = int(text, 16)
        elif format == "stge_decimal":
            if not re.fullmatch(r"[0-9]{1,10}", text):
                return None
            value = int(text, 10)
        elif format == "distributor_index":
            if not re.fullmatch(r"[0-9]{1,10}", text) or int(text) not in {1, 2, 3, 4}:
                return None
            return index_map.get(int(text)) if index_map.get(int(text)) in PERIODS else None
        else:
            return None
        if value > 0xFFFFFFFF or value & (1 << 16):
            return None
        index = ((value >> 14) & 3) + 1
        return index_map.get(index) if index_map.get(index) in PERIODS else None
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Tariff:
    """All unit components in EUR/kWh, subscriptions in EUR/month."""

    supply: Decimal
    guarantees: Decimal
    obligations: Decimal
    distribution_hph: Decimal
    distribution_hch: Decimal
    distribution_hpb: Decimal
    distribution_hcb: Decimal
    subscription_supply: Decimal
    subscription_distribution: Decimal
    excise: Decimal
    vat: Decimal
    cta: Decimal

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> Tariff:
        values: dict[str, Decimal] = {}
        for key in cls.__dataclass_fields__:
            value = decimal_value(config.get(key, DEFAULTS[key]))
            if value is None or (key in {"vat", "cta"} and value > HUNDRED):
                raise ValueError(f"Invalid tariff component: {key}")
            values[key] = value
        return cls(**values)

    def unit_htt(self, period: str) -> Decimal:
        if period not in PERIODS:
            raise ValueError(f"Unknown period: {period}")
        return self.supply + self.guarantees + self.obligations + getattr(self, f"distribution_{period.lower()}")

    def unit_ttc(self, period: str) -> Decimal:
        return (self.unit_htt(period) + self.excise) * (ONE + self.vat / HUNDRED)

    def monthly_htt(self) -> Decimal:
        return self.subscription_supply + self.subscription_distribution

    def monthly_ttc(self) -> Decimal:
        cta = self.subscription_distribution * self.cta / HUNDRED
        return (self.monthly_htt() + cta) * (ONE + self.vat / HUNDRED)


def _iso(value: str | None) -> datetime | None:
    if not value:
        return None
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Ledger timestamps must have a timezone")
    return result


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


class Ledger:
    """One atomic, JSON-serializable store for baselines and accrued costs."""

    def __init__(self, config: dict[str, Any], snapshot: dict[str, Any] | None = None):
        self.tariff = Tariff.from_config(config)
        self.records: dict[str, dict[str, Any]] = {}
        self.notes: list[str] = []
        self.started_at: str | None = None
        self.fixed_last_at: str | None = None
        self.fixed_htt = ZERO
        self.fixed_ttc = ZERO
        self.fixed_rate_htt = self.tariff.monthly_htt()
        self.fixed_rate_ttc = self.tariff.monthly_ttc()
        for period in PERIODS:
            self.records[period] = {
                "source_id": None, "baseline": None, "last_at": None,
                "energy": ZERO, "cost_htt": ZERO, "cost_ttc": ZERO,
                "rate_htt": self.tariff.unit_htt(period),
                "rate_ttc": self.tariff.unit_ttc(period), "status": "waiting",
            }
        if snapshot is not None:
            self._restore(snapshot)

    def _restore(self, snapshot: dict[str, Any]) -> None:
        """Fail loudly on corruption rather than silently lose accounting history."""
        if snapshot.get("version") != 1 or set(snapshot["records"]) != set(PERIODS):
            raise ValueError("Unsupported or incomplete ledger")
        decimal_keys = {"baseline", "energy", "cost_htt", "cost_ttc", "rate_htt", "rate_ttc"}
        for period, saved in snapshot["records"].items():
            record = self.records[period]
            for key in record:
                value = saved[key]
                if key in decimal_keys:
                    if key == "baseline" and value is None:
                        record[key] = None
                    else:
                        number = decimal_value(value)
                        if number is None:
                            raise ValueError(f"Invalid ledger number: {period}/{key}")
                        record[key] = number
                else:
                    record[key] = value
            _iso(record["last_at"])
        for key in ("fixed_htt", "fixed_ttc", "fixed_rate_htt", "fixed_rate_ttc"):
            number = decimal_value(snapshot[key])
            if number is None:
                raise ValueError(f"Invalid ledger number: {key}")
            setattr(self, key, number)
        self.started_at = snapshot.get("started_at")
        self.fixed_last_at = snapshot.get("fixed_last_at")
        _iso(self.started_at)
        _iso(self.fixed_last_at)
        self.notes = list(snapshot.get("notes", []))[-12:]

    def _note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)
            self.notes = self.notes[-12:]

    def observe(self, period: str, raw: Any, unit: str | None, source_id: str, at: datetime) -> Decimal:
        """Account for a single cumulative index. Return newly tracked kWh."""
        if period not in PERIODS or at.tzinfo is None:
            raise ValueError("Known period and aware timestamp required")
        record = self.records[period]
        current = parse_energy(raw, unit)
        if current is None:
            record["status"] = "unavailable"
            return ZERO
        if record["baseline"] is None or record["source_id"] != source_id:
            if record["baseline"] is not None:
                self._note(f"{period}: source changed; a new baseline was established without billing its history")
            self.rebase(period, raw, unit, source_id, at, explicit=False)
            return ZERO
        if current < record["baseline"]:
            record["status"] = "index_decreased"
            return ZERO
        last = _iso(record["last_at"])
        if last is not None and at.timestamp() < last.timestamp():
            record["status"] = "clock_reversed"
            return ZERO
        delta = current - record["baseline"]
        new_htt = self.tariff.unit_htt(period)
        new_ttc = self.tariff.unit_ttc(period)
        if delta and (record["rate_htt"] != new_htt or record["rate_ttc"] != new_ttc):
            self._note(f"{period}: tariff changed between observations; the unobserved increment uses the previous tariff")
        if delta and last and at.timestamp() - last.timestamp() > 300:
            self._note(f"{period}: readings were absent for more than 5 minutes; recovered usage is recorded on return")
        record["energy"] += delta
        record["cost_htt"] += delta * record["rate_htt"]
        record["cost_ttc"] += delta * record["rate_ttc"]
        record["baseline"] = current
        record["last_at"] = at.isoformat()
        record["rate_htt"] = new_htt
        record["rate_ttc"] = new_ttc
        record["status"] = "ready"
        return delta

    def rebase(self, period: str, raw: Any, unit: str | None, source_id: str, at: datetime, *, explicit: bool = True) -> bool:
        """Accept a replaced/reset meter's current baseline without resetting totals."""
        if period not in PERIODS or at.tzinfo is None:
            raise ValueError("Known period and aware timestamp required")
        current = parse_energy(raw, unit)
        if current is None:
            return False
        record = self.records[period]
        record.update({
            "source_id": source_id, "baseline": current, "last_at": at.isoformat(),
            "rate_htt": self.tariff.unit_htt(period), "rate_ttc": self.tariff.unit_ttc(period),
            "status": "ready",
        })
        if self.started_at is None:
            self.started_at = at.isoformat()
        if explicit:
            self._note(f"{period}: baseline manually accepted at {at.isoformat()}; prior totals kept")
        return True

    def accrue_fixed(self, at: datetime, timezone: str) -> None:
        """Accrue subscription from initial setup, separately from consumed kWh."""
        if at.tzinfo is None:
            raise ValueError("Timezone-aware date required")
        previous = _iso(self.fixed_last_at)
        if previous is not None:
            if at.timestamp() < previous.timestamp():
                return
            fraction = month_fraction(previous, at, timezone)
            self.fixed_htt += fraction * self.fixed_rate_htt
            self.fixed_ttc += fraction * self.fixed_rate_ttc
            if fraction and (self.fixed_rate_htt != self.tariff.monthly_htt() or self.fixed_rate_ttc != self.tariff.monthly_ttc()):
                self._note("Subscription changed between observations; the gap uses the previous monthly amount")
        self.fixed_last_at = at.isoformat()
        self.fixed_rate_htt = self.tariff.monthly_htt()
        self.fixed_rate_ttc = self.tariff.monthly_ttc()

    @property
    def total_energy(self) -> Decimal:
        return sum((record["energy"] for record in self.records.values()), ZERO)

    @property
    def cost_htt(self) -> Decimal:
        return sum((record["cost_htt"] for record in self.records.values()), ZERO)

    @property
    def cost_ttc(self) -> Decimal:
        return sum((record["cost_ttc"] for record in self.records.values()), ZERO)

    @property
    def initialized(self) -> bool:
        return all(record["baseline"] is not None for record in self.records.values())

    @property
    def ready(self) -> bool:
        return all(record["status"] == "ready" for record in self.records.values())

    def snapshot(self) -> dict[str, Any]:
        return {
            "version": 1,
            "records": {
                period: {key: str(value) if isinstance(value, Decimal) else value for key, value in record.items()}
                for period, record in self.records.items()
            },
            "started_at": self.started_at,
            "fixed_last_at": self.fixed_last_at,
            "fixed_htt": str(self.fixed_htt), "fixed_ttc": str(self.fixed_ttc),
            "fixed_rate_htt": str(self.fixed_rate_htt), "fixed_rate_ttc": str(self.fixed_rate_ttc),
            "notes": list(self.notes),
        }

"""Durable, permission-neutral hourly observations for day and month views.

The accounting ledger is never readjusted here. Device values are inclusive;
selection, permissions and parent/child subtraction belong to the query layer.
"""

from __future__ import annotations

import asyncio
from bisect import bisect_right
from collections import OrderedDict, deque
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import logging
import math
from time import monotonic
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .hourly import analyze_day, day_bounds, hour_windows
from .hourly_api import _native_devices, _read_history, convert_history, _real_sample, resolve_sources
from .tariff_calendar import TariffCalendar

_LOGGER = logging.getLogger(__name__)
PARIS = ZoneInfo("Europe/Paris")
UTC = timezone.utc
MAX_TRACKED_SOURCES = 60
MAX_BACKFILL_DAYS = 366
COLLECTION_BATCH_SIZE = 30
REFRESH_INTERVAL = timedelta(minutes=15)
MUTABLE_WINDOW = timedelta(hours=48)
ANCHOR_RETENTION = timedelta(hours=72)
MAX_CACHED_MONTHS = 4
_VERSION = 1
_QUALITY_KEYS = (
    "approximate_time_allocation", "allocated_cross_boundary_count",
    "cross_tariff_intervals", "max_interval_seconds", "max_boundary_distance_seconds",
)


def _key(entry_id: str) -> str:
    return f"{DOMAIN}.{entry_id}.archive"


def _valid_month(month) -> bool:
    try:
        return isinstance(month, str) and date.fromisoformat(f"{month}-01").strftime("%Y-%m") == month
    except (ValueError, TypeError):
        return False


def _number_or_none(value) -> bool:
    return value is None or isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _validate_month(saved, month):
    """Reject damaged files before any mutation or later save is possible."""
    try:
        assert isinstance(saved, dict) and saved.get("schema") == _VERSION
        assert isinstance(saved.get("days"), dict)
        for day, hours in saved["days"].items():
            assert date.fromisoformat(day).isoformat() == day and day[:7] == month
            assert isinstance(hours, dict) and len(hours) <= 25
            for key, row in hours.items():
                assert isinstance(row, dict)
                start, end = datetime.fromisoformat(row["s"]), datetime.fromisoformat(row["e"])
                assert start.tzinfo is not None and end.tzinfo is not None
                assert str(int(start.timestamp())) == key and end.timestamp() - start.timestamp() == 3600
                assert row.get("p") in {None, "HPH", "HCH", "HPB", "HCB"} and _number_or_none(row.get("r"))
                assert isinstance(row.get("d"), dict) and len(row["d"]) <= MAX_TRACKED_SOURCES
                for value in [row["g"], *row["d"].values()]:
                    assert isinstance(value, list) and len(value) == 4 and isinstance(value[0], str)
                    assert _number_or_none(value[1]) and _number_or_none(value[2])
                    assert isinstance(value[3], list) and len(value[3]) == len(_QUALITY_KEYS)
                assert isinstance(row.get("i", []), list)
    except (AssertionError, ValueError, TypeError, KeyError) as error:
        raise ValueError("Un mois archivé est invalide ; il ne sera pas écrasé.") from error


def tariff_date(now: datetime) -> date:
    """The six minutes following midnight still belong to yesterday."""
    return (now.astimezone(PARIS) - timedelta(minutes=6)).date()


def _quality_pack(quality: dict) -> list:
    return [quality.get(key, False if index == 0 else 0) for index, key in enumerate(_QUALITY_KEYS)]


def _quality_unpack(values: list) -> dict:
    quality = dict(zip(_QUALITY_KEYS, values))
    quality.update(
        allocation_method="dominant_overlap",
        cross_boundary_intervals=quality.get("allocated_cross_boundary_count", 0),
        max_gap_seconds=quality.get("max_interval_seconds", 0),
    )
    return quality


def pack_hour(hour: dict, identities: dict[str, str]) -> dict:
    """Compact monthly files: names and hierarchy are deliberately not stored."""
    return {
        "s": hour["start"], "e": hour["end"], "p": hour.get("period"),
        "r": hour.get("unit_price"),
        "g": [hour["status"], hour.get("total_energy_kwh"), hour.get("total_cost"), _quality_pack(hour.get("quality", {}))],
        "d": {
            identities[device["id"]]: [device["status"], device.get("energy_kwh"), device.get("cost"), _quality_pack(device.get("quality", {}))]
            for device in hour.get("devices", []) if device["id"] in identities
        },
        "i": hour.get("issues", []),
    }


def unpack_hour(row: dict, selected: dict[str, str]) -> dict:
    """Map stable archive identities to the authorized current entity IDs."""
    return {
        "start": row["s"], "end": row["e"], "period": row.get("p"),
        "unit_price": row.get("r"), "status": row["g"][0],
        "total_energy_kwh": row["g"][1], "total_cost": row["g"][2],
        "quality": _quality_unpack(row["g"][3]),
        "devices": [
            {"id": selected[identity], "name": selected[identity], "parent_id": None,
             "status": value[0], "energy_kwh": value[1], "cost": value[2],
             "quality": _quality_unpack(value[3])}
            for identity, value in row.get("d", {}).items() if identity in selected
        ],
        "issues": list(row.get("i", [])),
        "breakdown_status": "unavailable",
        "unallocated_cost": None, "unallocated_energy_kwh": None,
    }


def merge_hour(old: dict | None, new: dict, mutable: bool) -> dict:
    """Never degrade valid cells, discard unrequested devices or change rates."""
    if old is None:
        return deepcopy(new)
    merged = deepcopy(old)
    if old.get("p") is None or old.get("r") is None:
        merged["p"], merged["r"] = new.get("p"), new.get("r")
    if old["g"][0] != "ok" or mutable and new["g"][0] == "ok":
        merged["g"] = deepcopy(new["g"])
        merged["i"] = list(new.get("i", []))
    for identity, value in new.get("d", {}).items():
        prior = merged["d"].get(identity)
        if prior is None or prior[0] != "ok" or mutable and value[0] == "ok":
            merged["d"][identity] = deepcopy(value)
            # A re-evaluated interval keeps the price already recorded for it.
            if value[0] == "ok" and value[1] is not None and merged.get("r") is not None:
                merged["d"][identity][2] = float(Decimal(str(value[1])) * Decimal(str(merged["r"])))
    return merged


def pinned_tariff_streams(streams: dict, calendar: TariffCalendar, start: datetime, end: datetime, rows: list[dict]) -> dict:
    """Use observed prices, retaining each already archived hour's tariff.

Only tariff states are synthesized at their known change times. Numeric meter
observations keep their original timestamps and are never interpolated.
"""
    begin, stop = start.timestamp(), end.timestamp()
    pinned = [row for row in rows if row.get("p") and row.get("r") is not None]
    pinned.sort(key=lambda row: datetime.fromisoformat(row["s"]).timestamp())
    pin_times = [datetime.fromisoformat(row["s"]).timestamp() for row in pinned]
    price_samples = {}
    times = {begin, stop}
    for period in ("hph", "hch", "hpb", "hcb"):
        samples = sorted(streams.get(f"price_{period}", []), key=lambda sample: sample["at"])
        price_samples[period.upper()] = ([sample["at"] for sample in samples], samples)
        times.update(sample["at"] for sample in samples if begin <= sample["at"] <= stop)
    cursor = begin - begin % 60
    while cursor <= stop:
        if cursor >= begin:
            times.add(cursor)
        cursor += 60
    for row in pinned:
        times.update((datetime.fromisoformat(row["s"]).timestamp(), datetime.fromisoformat(row["e"]).timestamp()))
    period_stream, price_stream = [], []
    previous = None
    for at in sorted(time for time in times if begin <= time <= stop):
        index = bisect_right(pin_times, at) - 1
        row = pinned[index] if index >= 0 else None
        if row is not None and at < datetime.fromisoformat(row["e"]).timestamp():
            period, value, unit = row["p"], row["r"], "EUR/kWh"
        else:
            period = calendar.period_at(datetime.fromtimestamp(at, UTC))
            price_times, samples = price_samples[period]
            index = bisect_right(price_times, at) - 1
            sample = samples[index] if index >= 0 else {}
            value, unit = sample.get("state", "unavailable"), sample.get("unit")
        state = (period, str(value), unit)
        if state != previous:
            period_stream.append({"at": at, "state": period, "unit": None, "synthetic": True})
            price_stream.append({"at": at, "state": str(value), "unit": unit, "synthetic": True})
            previous = state
    return {**streams, "period": period_stream, "price": price_stream}


def _analyze_archive_day(day, now, streams, devices, calendar, start, end, rows):
    """CPU work stays outside Home Assistant's event loop."""
    pinned = pinned_tariff_streams(streams, calendar, start, end, rows)
    return analyze_day(day, now, pinned, devices, calendar_config=None)


def _unpack_selected(rows, selected):
    return sorted((unpack_hour(row, selected) for row in rows), key=lambda hour: datetime.fromisoformat(hour["start"]).timestamp())


class ArchiveManager:
    """One independent durable archive per configured electricity installation."""

    def __init__(self, hass, entry):
        self.hass, self.entry = hass, entry
        self.store = Store(hass, _VERSION, _key(entry.entry_id))
        self.sources: dict[str, dict] = {}
        self.anchors: dict[str, list[dict]] = {}
        self.month_names: set[str] = set()
        self._months: OrderedDict[str, dict] = OrderedDict()
        self._dirty_months: set[str] = set()
        self._lock = asyncio.Lock()
        self._pending: deque[str] = deque()
        self._queued: set[str] = set()
        self._worker = None
        self._active_day = None
        self._unsubscribers = []
        self._started = False
        self._stopped = False
        self._manifest_dirty = False
        self.latest_error = None
        self.backfill_limit_days = 0
        self._last_refresh: dict[str, float] = {}

    async def async_start(self):
        saved = await self.store.async_load()
        if saved is not None:
            if not isinstance(saved, dict) or saved.get("schema") != _VERSION or not isinstance(saved.get("sources"), dict) or not isinstance(saved.get("months"), list) or not isinstance(saved.get("anchors"), dict):
                raise ValueError("L'archive enregistrée est invalide ; elle est conservée sans modification.")
            if len(saved["sources"]) > MAX_TRACKED_SOURCES or any(not isinstance(key, str) or not isinstance(value, dict) or not isinstance(value.get("entity_id"), str) for key, value in saved["sources"].items()):
                raise ValueError("La liste des sources archivées est invalide.")
            if any(not _valid_month(month) for month in saved["months"]) or any(
                not isinstance(identity, str) or not isinstance(samples, list) or any(
                    not isinstance(sample, dict) or not isinstance(sample.get("at"), (int, float)) or not math.isfinite(sample["at"])
                    for sample in samples
                ) for identity, samples in saved["anchors"].items()
            ):
                raise ValueError("Les repères temporels de l'archive sont invalides.")
            self.sources = saved["sources"]
            self.month_names = set(saved["months"])
            self.anchors = saved["anchors"]
        self._started = True
        self._stopped = False
        await self.async_merge_native()
        self._unsubscribers = [
            async_track_time_interval(self.hass, self._on_tick, REFRESH_INTERVAL),
            self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._on_stop),
        ]
        self.schedule_backfill()

    def source_identity(self, entity_id: str) -> str:
        registered = er.async_get(self.hass).async_get(entity_id)
        return f"registry:{registered.id}" if registered is not None else f"entity:{entity_id}"

    def known_source(self, entity_id: str) -> bool:
        return self.source_identity(entity_id) in self.sources

    def _current_entity(self, identity: str, source: dict) -> str | None:
        registry = er.async_get(self.hass)
        if identity.startswith("registry:"):
            registered = registry.async_get(identity.removeprefix("registry:"))
            return registered.entity_id if registered is not None else None
        # Never silently attach an old unregistered source to a newly registered meter.
        entity_id = source["entity_id"]
        return entity_id if self.source_identity(entity_id) == identity else None

    async def async_register_sources(self, devices: list[dict]) -> list[str]:
        """Merge already-authorized devices without replacing another card's list."""
        warnings, changed = [], False
        async with self._lock:
            for device in devices:
                if not device.get("supported", True):
                    continue
                entity_id = device.get("id", device.get("entity", ""))
                identity = self.source_identity(entity_id)
                if identity in self.sources:
                    if self.sources[identity]["entity_id"] != entity_id:
                        self.sources[identity]["entity_id"] = entity_id
                        changed = True
                    continue
                if len(self.sources) >= MAX_TRACKED_SOURCES:
                    warnings.append("La limite de 60 sources suivies par installation est atteinte ; cet équipement ne peut pas être ajouté à l'archive.")
                    continue
                self.sources[identity] = {"entity_id": entity_id, "added_at": dt_util.utcnow().isoformat()}
                changed = True
            if changed:
                self._manifest_dirty = True
                await self._save_locked()
        if changed and self._started and not self._stopped:
            self.schedule_backfill()
        return list(dict.fromkeys(warnings))

    async def async_merge_native(self):
        requested, _ = await _native_devices(self.hass, limit=None)
        accepted = []
        for item in requested:
            entity_id = item.get("entity", "")
            state = self.hass.states.get(entity_id)
            if state is not None and entity_id.startswith("sensor.") and state.attributes.get("state_class") in {"total", "total_increasing"} and state.attributes.get("unit_of_measurement") in {"Wh", "kWh", "MWh"}:
                accepted.append({"id": entity_id})
        await self.async_register_sources(accepted)

    def _backfill_dates(self, now: datetime) -> list[str]:
        from homeassistant.components.recorder import get_instance

        self.backfill_limit_days = max(1, min(MAX_BACKFILL_DAYS, int(get_instance(self.hass).keep_days)))
        today = tariff_date(now)
        oldest = today - timedelta(days=self.backfill_limit_days - 1)
        started = getattr(self.entry.runtime_data.ledger, "started_at", None)
        oldest = max(oldest, tariff_date(datetime.fromisoformat(started))) if started else today
        return [(today - timedelta(days=offset)).isoformat() for offset in range(max(0, (today - oldest).days + 1))]

    @callback
    def schedule_backfill(self):
        if self._stopped or not self._started:
            return
        self._enqueue(self._backfill_dates(dt_util.utcnow()))

    @callback
    def schedule_current_if_due(self, first: str, last: str):
        """An open card stays fresh without triggering a synchronous year scan."""
        if self._stopped or not self._started:
            return
        day = tariff_date(dt_util.utcnow()).isoformat()
        if not first <= day < last or day in self._queued or day == self._active_day:
            return
        current = monotonic()
        previous = self._last_refresh.get(day)
        if previous is not None and current - previous < 60:
            return
        self._last_refresh[day] = current
        self._enqueue([day])

    @callback
    def _enqueue(self, days):
        for day in days:
            if day not in self._queued and day != self._active_day:
                self._pending.append(day)
                self._queued.add(day)
        if self._pending and (self._worker is None or self._worker.done()):
            self._worker = self.hass.async_create_background_task(self._drain_queue(), f"{DOMAIN} archive {self.entry.entry_id}")

    async def _on_tick(self, now):
        if self._stopped:
            return
        try:
            await self.async_merge_native()
            today = tariff_date(now)
            # Three tariff days cover the exact mutable 48 h, including DST.
            self._enqueue([(today - timedelta(days=index)).isoformat() for index in range(3)])
        except Exception:
            self.latest_error = "Le suivi des archives est momentanément indisponible."
            _LOGGER.exception("Impossible de planifier la mise à jour des archives électricité")

    async def _drain_queue(self):
        while self._pending and not self._stopped:
            day = self._pending.popleft()
            self._queued.discard(day)
            self._active_day = day
            try:
                await self.async_refresh_day(day)
                self.latest_error = None
            except asyncio.CancelledError:
                raise
            except Exception:
                self.latest_error = "Une partie de l'archive n'a pas pu être mise à jour ; les valeurs conservées restent disponibles."
                _LOGGER.exception("Impossible d'archiver la journée %s", day)
            finally:
                self._active_day = None
            await asyncio.sleep(0)

    async def _load_month_locked(self, month: str) -> dict:
        if month in self._months:
            self._months.move_to_end(month)
            return self._months[month]
        saved = await Store(self.hass, _VERSION, f"{_key(self.entry.entry_id)}.{month}").async_load()
        if saved is None:
            if month in self.month_names:
                raise ValueError("Un mois archivé est absent ou illisible ; il ne sera pas écrasé.")
            saved = {"schema": _VERSION, "days": {}}
        _validate_month(saved, month)
        self._months[month] = saved
        while len(self._months) > MAX_CACHED_MONTHS:
            candidate = next((name for name in self._months if name not in self._dirty_months and name != month), None)
            if candidate is None:
                break
            del self._months[candidate]
        return saved

    def _capture_anchors(self, numeric_sources: dict[str, str], now: datetime):
        cutoff = (now - ANCHOR_RETENTION).timestamp()
        for identity, entity_id in numeric_sources.items():
            samples = self.anchors.setdefault(identity, [])
            state = self.hass.states.get(entity_id)
            if state is not None:
                at = getattr(state, "last_reported", None) or getattr(state, "last_updated", None)
                # Keep at most one genuine live report per minute. Unselected
                # live reports are not supplied to analysis at all.
                if at is not None and at <= now and (not samples or at.timestamp() - samples[-1]["at"] >= 60):
                    if samples and at.timestamp() - samples[-1]["at"] > MUTABLE_WINDOW.total_seconds():
                        self._schedule_long_gap(samples[-1]["at"], at)
                    sample = convert_history({entity_id: [_real_sample(state, at)]}, now).get(entity_id, [])
                    samples.extend(sample)
                    self._manifest_dirty = True
            prior = [sample for sample in samples if sample["at"] < cutoff]
            kept = ([prior[-1]] if prior else []) + [sample for sample in samples if sample["at"] >= cutoff]
            if kept != samples:
                self.anchors[identity] = kept
                self._manifest_dirty = True

    @callback
    def _schedule_long_gap(self, previous: float, observed: datetime):
        """A slow meter's next real reading can close older missing hours."""
        if not self._started or self._stopped:
            return
        last = tariff_date(observed)
        first = max(tariff_date(datetime.fromtimestamp(previous, UTC)), last - timedelta(days=MAX_BACKFILL_DAYS - 1))
        started = getattr(self.entry.runtime_data.ledger, "started_at", None)
        if started:
            first = max(first, tariff_date(datetime.fromisoformat(started)))
        self._enqueue([(last - timedelta(days=offset)).isoformat() for offset in range(max(0, (last - first).days + 1))])

    async def async_refresh_day(self, day: str):
        """Collect one bounded day in batches; no query writes to the ledger."""
        now = dt_util.utcnow()
        self._last_refresh[day] = monotonic()
        start, stop = day_bounds(day)
        windows = hour_windows(day, now)
        if not windows:
            return
        sources = resolve_sources(self.hass, self.entry)
        calendar = TariffCalendar.from_config(self.entry.runtime_data.config)
        async with self._lock:
            month = await self._load_month_locked(day[:7])
            old_rows = month["days"].get(day, {})
            active = {identity: entity_id for identity, source in self.sources.items() if (entity_id := self._current_entity(identity, source)) is not None}
            groups = [list(active.items())[offset:offset + COLLECTION_BATCH_SIZE] for offset in range(0, len(active), COLLECTION_BATCH_SIZE)] or [[]]
            mutable = stop > now - MUTABLE_WINDOW
            for group in groups:
                if not mutable and len(old_rows) == len(windows) and all(row["g"][0] == "ok" and all(row.get("d", {}).get(identity, [None])[0] == "ok" for identity, _ in group) for row in old_rows.values()):
                    continue
                devices = [{"id": entity_id, "name": entity_id, "parent_id": None, "supported": True} for _, entity_id in group]
                identities = {entity_id: identity for identity, entity_id in group}
                numeric = {"global:total_cost": sources["total_cost"], "global:total_energy": sources["total_energy"], **dict(group)}
                self._capture_anchors(numeric, now)
                query_start, query_end = start - timedelta(hours=1), min(stop + timedelta(hours=1), now)
                observations = await _read_history(self.hass, sorted(set(sources.values()) | set(identities)), query_start, query_end, list(numeric.values()), now, include_live=False)
                for identity, entity_id in numeric.items():
                    observations.setdefault(entity_id, []).extend(self.anchors.get(identity, []))
                streams = {key: observations.get(entity_id, []) for key, entity_id in sources.items()}
                streams.update({f"device:{entity_id}": observations.get(entity_id, []) for entity_id in identities})
                # Archived rate/period snapshots outrank subsequently edited
                # settings; genuine recorded tariff changes remain visible.
                analyzed = await self.hass.async_add_executor_job(
                    _analyze_archive_day, day, now, streams, devices, calendar,
                    query_start, query_end, list(old_rows.values()),
                )
                for hour in analyzed["hours"]:
                    slot = str(int(datetime.fromisoformat(hour["start"]).timestamp()))
                    packed = pack_hour(hour, identities)
                    previous = old_rows.get(slot)
                    recent = datetime.fromisoformat(hour["end"]) > now - MUTABLE_WINDOW
                    merged = merge_hour(previous, packed, recent)
                    if previous != merged:
                        old_rows[slot] = merged
                        month["days"][day] = old_rows
                        self._dirty_months.add(day[:7])
                await self._save_locked()

    async def async_get_hours(self, first: str, last: str, devices: list[dict]) -> list[dict]:
        """Return only selected, already-authorized sources, never other names."""
        selected = {self.source_identity(device["id"]): device["id"] for device in devices}
        rows = []
        async with self._lock:
            cursor, end = date.fromisoformat(first), date.fromisoformat(last)
            while cursor < end:
                month = await self._load_month_locked(cursor.isoformat()[:7])
                # Stored rows are replaced atomically, never changed in place.
                # References form a stable snapshot after releasing the lock.
                rows.extend(month["days"].get(cursor.isoformat(), {}).values())
                cursor += timedelta(days=1)
        return await self.hass.async_add_executor_job(_unpack_selected, rows, selected)

    def metadata(self) -> dict:
        pending = len(self._pending) + int(self._active_day is not None)
        return {
            "durable": True, "backfill_pending": bool(pending), "pending_days": pending,
            "tracked_sources": len(self.sources), "max_tracked_sources": MAX_TRACKED_SOURCES,
            "backfill_limit_days": self.backfill_limit_days, "latest_error": self.latest_error,
        }

    async def _save_locked(self):
        for month in list(self._dirty_months):
            await Store(self.hass, _VERSION, f"{_key(self.entry.entry_id)}.{month}").async_save(self._months[month])
            self._dirty_months.remove(month)
            self.month_names.add(month)
            self._manifest_dirty = True
        if self._manifest_dirty:
            await self.store.async_save({"schema": _VERSION, "sources": self.sources, "months": sorted(self.month_names), "anchors": self.anchors})
            self._manifest_dirty = False

    async def _on_stop(self, event):
        await self.async_stop()

    async def async_stop(self):
        if self._stopped:
            return
        self._stopped = True
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        if self._worker is not None and not self._worker.done():
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
        if self._started:
            async with self._lock:
                await self._save_locked()


async def async_remove_archive(hass, entry_id: str):
    """Remove only this entry's own known archive shards."""
    store = Store(hass, _VERSION, _key(entry_id))
    saved = await store.async_load()
    if isinstance(saved, dict):
        for month in saved.get("months", []):
            # Month keys are validated before they become storage paths.
            if not _valid_month(month):
                continue
            await Store(hass, _VERSION, f"{_key(entry_id)}.{month}").async_remove()
    await store.async_remove()

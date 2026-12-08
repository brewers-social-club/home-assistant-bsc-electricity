"""Read-only hourly chart API backed by raw Recorder observations."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
import json
import logging
from time import monotonic
from typing import Any

import probatio

from homeassistant.auth.permissions import filter_entity_ids_by_permission
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.components.recorder import get_instance, history
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback, valid_entity_id
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .hourly import analyze_day, day_bounds
from .tariff_calendar import CALENDAR_DEFAULTS, TariffCalendar

_LOGGER = logging.getLogger(__name__)
_DATA_KEY = f"{DOMAIN}_hourly_api"
_CACHE_SECONDS = 30
_CACHE_LIMIT = 12
_MAX_DEVICES = 30
_LOOKBACK = timedelta(hours=1)
_LOOKAHEAD = timedelta(hours=1)
_MAX_HISTORY_POINTS = 200_000
_RECORDER_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_ONE_MICROSECOND = timedelta(microseconds=1)

SOURCE_SUFFIXES = {
    "total_cost": "cout_consommation_ttc",
    "total_energy": "energie_suivie",
    "price_hph": "prix_hph_ttc",
    "price_hch": "prix_hch_ttc",
    "price_hpb": "prix_hpb_ttc",
    "price_hcb": "prix_hcb_ttc",
}

DEVICE_SCHEMA = probatio.Schema(
    {
        probatio.Required("entity"): probatio.All(str, probatio.Length(min=1, max=255)),
        probatio.Optional("name"): probatio.All(str, probatio.Length(max=128)),
        probatio.Optional("included_in_stat"): probatio.All(str, probatio.Length(max=255)),
    }
)


class HourlyDataError(Exception):
    """An actionable websocket error without exposing recorder internals."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@callback
def async_setup(hass: HomeAssistant) -> None:
    """Register the command once, including when several entries are loaded."""
    if _DATA_KEY in hass.data:
        return
    hass.data[_DATA_KEY] = {"cache": OrderedDict(), "lock": asyncio.Lock()}
    websocket_api.async_register_command(hass, ws_hourly)


def resolve_sources(hass: HomeAssistant, entry: Any) -> dict[str, str]:
    """Resolve renamed entities by integration unique IDs, never display names."""
    registry = er.async_get(hass)
    resolved = {}
    for key, suffix in SOURCE_SUFFIXES.items():
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{suffix}"
        )
        if entity_id is None:
            raise HourlyDataError(
                "source_unavailable",
                "Les capteurs de suivi ne sont pas encore disponibles. Vérifiez que l'intégration est chargée.",
            )
        resolved[key] = entity_id
    return resolved


def _can_read(user: Any, entity_ids: list[str]) -> bool:
    if user is None:
        return False
    return set(filter_entity_ids_by_permission(user, entity_ids, POLICY_READ)) == set(entity_ids)


def _select_entry(hass: HomeAssistant, user: Any, entry_id: str | None):
    """Do not enumerate configurations whose source entities are unreadable."""
    readable = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        try:
            sources = resolve_sources(hass, entry)
        except HourlyDataError:
            continue
        if _can_read(user, list(sources.values())):
            readable.append((entry, sources))
    if entry_id:
        for entry, sources in readable:
            if entry.entry_id == entry_id:
                return entry, sources, None
        raise HourlyDataError(
            "not_found", "Cette installation est indisponible ou vous n'avez pas accès à ses capteurs."
        )
    if not readable:
        raise HourlyDataError(
            "not_found", "Aucune installation BSC Électricité accessible n'est chargée."
        )
    if len(readable) > 1:
        return None, None, {
            "schema_version": 1,
            "selection_required": True,
            "entries": [
                {"entry_id": entry.entry_id, "name": entry.title}
                for entry, _ in readable
            ],
        }
    return *readable[0], None


async def _native_devices(hass: HomeAssistant, *, limit=_MAX_DEVICES) -> tuple[list[dict[str, Any]], list[str]]:
    """Read the same electric equipment list as the native Energy dashboard."""
    if "energy" not in hass.config.components:
        return [], ["Ajoutez des équipements au tableau Énergie, ou renseignez leurs capteurs dans la carte."]
    from homeassistant.components.energy.data import async_get_manager

    manager = await async_get_manager(hass)
    if manager.data is None:
        return [], ["Le tableau Énergie ne contient pas encore d'équipements configurés."]
    devices = [
        {
            "entity": device.get("stat_consumption", ""),
            "name": device.get("name", ""),
            "included_in_stat": device.get("included_in_stat", ""),
        }
        for device in manager.data.get("device_consumption", [])
    ]
    if limit is not None and len(devices) > limit:
        raise HourlyDataError(
            "too_many_devices", "Sélectionnez au maximum 30 équipements dans la configuration de la carte."
        )
    return devices, []


def prepare_devices(hass: HomeAssistant, user: Any, requested: list[dict[str, Any]]):
    """Check real cumulative-energy entities and permissions before any query."""
    devices: list[dict[str, Any]] = []
    warnings: list[str] = []
    entity_ids: list[str] = []
    seen = set()
    for item in requested:
        entity_id = item.get("entity", "")
        if entity_id in seen:
            continue
        seen.add(entity_id)
        actual_entity = isinstance(entity_id, str) and valid_entity_id(entity_id)
        if not _can_read(user, [entity_id]):
            # Do not expose a restricted entity's name, parent, or state.
            warnings.append("Un équipement a été omis car vous n'avez pas accès à son capteur.")
            continue
        state = hass.states.get(entity_id) if actual_entity else None
        name = item.get("name") or (
            state.attributes.get("friendly_name") if state is not None else None
        ) or entity_id or "Équipement sans capteur d'énergie"
        parent_id = item.get("included_in_stat") or None
        if parent_id and not _can_read(user, [parent_id]):
            parent_id = None
            warnings.append("Le rattachement à un compteur parent inaccessible a été omis.")
        device = {
            "id": entity_id,
            "name": str(name),
            "parent_id": parent_id,
        }
        if not actual_entity:
            reason = "external_statistics"
        elif not entity_id.startswith("sensor.") or state is None:
            reason = "entity_unavailable"
        elif (
            state.attributes.get("state_class") not in {"total", "total_increasing"}
            or state.attributes.get("unit_of_measurement") not in {"Wh", "kWh", "MWh"}
        ):
            reason = "not_cumulative_energy"
        else:
            reason = None
        if reason:
            device.update(supported=False, reason=reason)
            warnings.append(
                f"{name} : un capteur d'énergie cumulée en Wh, kWh ou MWh avec historique brut est nécessaire."
            )
        else:
            device["supported"] = True
            entity_ids.append(entity_id)
        devices.append(device)
    return devices, entity_ids, warnings


def convert_history(raw: dict[str, list[Any]], query_start) -> dict[str, list[dict[str, Any]]]:
    """Keep real event times; explicitly mark Recorder's synthetic initial row."""
    converted = {}
    synthetic_at = query_start.timestamp()
    for entity_id, observations in raw.items():
        series = []
        for observation in observations:
            synthetic = None
            if isinstance(observation, dict):
                timestamp = observation.get("lu")
                if timestamp is None:
                    when = observation.get("last_updated") or observation.get("last_changed")
                    parsed = dt_util.parse_datetime(when) if isinstance(when, str) else when
                    timestamp = parsed.timestamp() if parsed else None
                attributes = observation.get("a", observation.get("attributes", {})) or {}
                value = observation.get("s", observation.get("state"))
                synthetic = observation.get("synthetic")
            else:
                timestamp = observation.last_updated.timestamp()
                attributes = observation.attributes
                value = observation.state
            if timestamp is None:
                continue
            # The BSC cumulative entities remain visible during a source gap,
            # but their completeness attribute must not become a zero-cost hour.
            if attributes.get("donnees_completes") is False or attributes.get("restored") is True:
                value = "unavailable"
            series.append(
                {
                    "at": float(timestamp),
                    "state": value,
                    "unit": attributes.get("unit_of_measurement"),
                    "synthetic": float(timestamp) == synthetic_at if synthetic is None else bool(synthetic),
                }
            )
        converted[entity_id] = sorted(series, key=lambda value: value["at"])
    return converted


def _real_sample(state, at=None):
    """Preserve a genuine stored or live state timestamp, including unchanged reports."""
    at = at or state.last_updated
    return {
        "s": state.state,
        "a": dict(state.attributes),
        "lu": at.timestamp(),
        "synthetic": False,
    }


def _history_with_neighbors(hass, entity_ids, numeric_ids, start, end, now):
    """Read one day's events and at most two indexed neighbor rows per counter."""
    raw = history.get_significant_states(
        hass, start, end, entity_ids, None, True, False, False, False,
    )
    for entity_id in numeric_ids:
        # Unlike the synthetic start snapshot, this public Recorder helper
        # retains the actual timestamp of the last stored change. LIMIT 1 keeps
        # slow or idle equipment usable without fetching days of extra history.
        before = history.state_changes_during_period(
            hass, _RECORDER_EPOCH, start + _ONE_MICROSECOND,
            entity_id, False, True, 1, False,
        )
        raw.setdefault(entity_id, []).extend(_real_sample(state) for state in before.get(entity_id, []))
        if end < now:
            after = history.state_changes_during_period(
                hass, end - _ONE_MICROSECOND, now + _ONE_MICROSECOND,
                entity_id, False, False, 1, False,
            )
            raw[entity_id].extend(_real_sample(state) for state in after.get(entity_id, []))
    return raw


async def _read_history(hass: HomeAssistant, entity_ids: list[str], start, end, numeric_ids=None, now=None, *, include_live=True):
    """Use actual counter neighbors and raw state history, never hourly statistics."""
    numeric_ids = numeric_ids or []
    now = now or dt_util.utcnow()
    live = {}
    for entity_id in numeric_ids if include_live else []:
        state = hass.states.get(entity_id)
        if state is None:
            continue
        at = getattr(state, "last_reported", None) or getattr(state, "last_updated", None)
        if at is not None and at <= now:
            # Capture before executor I/O; no observation is dated with `now`.
            live[entity_id] = _real_sample(state, at)
    raw = await get_instance(hass).async_add_executor_job(
        _history_with_neighbors, hass, entity_ids, numeric_ids, start, end, now,
    )
    for entity_id, sample in live.items():
        raw.setdefault(entity_id, []).append(sample)
    if sum(len(series) for series in raw.values()) > _MAX_HISTORY_POINTS:
        raise HourlyDataError(
            "too_much_history", "L'historique de cette journée est trop volumineux ; sélectionnez moins d'équipements."
        )
    return convert_history(raw, start)


async def async_build_response(hass: HomeAssistant, user: Any, msg: dict[str, Any]):
    """Build one authorized day without changing Energy settings or the ledger."""
    try:
        day_start, day_end = day_bounds(msg["date"])
    except (ValueError, TypeError) as error:
        raise HourlyDataError("invalid_date", "La date doit être une date valide au format AAAA-MM-JJ.") from error
    entry, sources, selection = _select_entry(hass, user, msg.get("entry_id"))
    if selection is not None:
        return selection
    manager = entry.runtime_data
    calendar_settings = {key: manager.config.get(key, default) for key, default in CALENDAR_DEFAULTS.items()}
    try:
        calendar = TariffCalendar.from_config(calendar_settings)
    except (ValueError, TypeError) as error:
        raise HourlyDataError(
            "invalid_calendar", "Le calendrier tarifaire est invalide. Vérifiez les saisons et horaires dans les options de l'intégration."
        ) from error
    requested = msg.get("devices", "energy")
    if requested == "energy":
        requested, warnings = await _native_devices(hass)
    else:
        warnings = []
    devices, device_sources, device_warnings = prepare_devices(hass, user, requested)
    warnings.extend(device_warnings)
    entity_ids = sorted(set(sources.values()) | set(device_sources))
    # Also enforce this on cache hits; entity permissions can change at runtime.
    if not _can_read(user, entity_ids):
        raise HourlyDataError("unauthorized", "L'accès aux capteurs nécessaires n'est pas autorisé.")
    now = dt_util.utcnow()
    if "recorder" not in hass.config.components:
        raise HourlyDataError("recorder_unavailable", "Activez Recorder pour consulter l'historique horaire.")
    data = hass.data.setdefault(_DATA_KEY, {"cache": OrderedDict(), "lock": asyncio.Lock()})
    cache_key = json.dumps(
        [entry.entry_id, msg["date"], sources, devices, warnings, calendar_settings], sort_keys=True
    )
    async with data["lock"]:
        cached = data["cache"].get(cache_key)
        if cached and monotonic() - cached[0] < _CACHE_SECONDS:
            return cached[1]
        query_start = day_start - _LOOKBACK
        query_end = min(day_end + _LOOKAHEAD, now)
        numeric_ids = sorted({sources["total_cost"], sources["total_energy"], *device_sources})
        observations = (
            await _read_history(hass, entity_ids, query_start, query_end, numeric_ids, now)
            if query_end > query_start else {}
        )
        streams = {key: observations.get(entity_id, []) for key, entity_id in sources.items()}
        streams.update(
            {f"device:{entity_id}": observations.get(entity_id, []) for entity_id in device_sources}
        )
        analyzed = analyze_day(
            msg["date"], now, streams, devices,
            allocation_method="dominant_overlap", calendar_config=manager.config,
        )
        response = {
            "schema_version": 1,
            "entry_id": entry.entry_id,
            "title": manager.config.get("name", entry.title),
            "date": msg["date"],
            "time_zone": "Europe/Paris",
            "offset_minutes": 6,
            "allocation_method": "dominant_overlap",
            "tariff_source": "configured_calendar",
            "generated_at": now.isoformat(),
            "tracking_status": {"ready": manager.ledger.ready, "period": calendar.period_at(now)},
            "devices": devices,
            **analyzed,
        }
        response["warnings"] = warnings + analyzed.get("warnings", [])
        data["cache"][cache_key] = (monotonic(), response)
        data["cache"].move_to_end(cache_key)
        while len(data["cache"]) > _CACHE_LIMIT:
            data["cache"].popitem(last=False)
        return response


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/hourly",
        probatio.Required("date"): probatio.All(str, probatio.Match(r"^\d{4}-\d{2}-\d{2}$")),
        probatio.Optional("entry_id"): probatio.All(str, probatio.Length(min=1, max=128)),
        probatio.Optional("devices", default="energy"): probatio.Any(
            "energy", probatio.All([DEVICE_SCHEMA], probatio.Length(max=_MAX_DEVICES))
        ),
    }
)
@websocket_api.async_response
async def ws_hourly(hass, connection, msg):
    """Return permission-filtered hourly costs to the local card."""
    try:
        response = await async_build_response(hass, connection.user, msg)
    except HourlyDataError as error:
        connection.send_error(msg["id"], error.code, str(error))
        return
    except Exception:
        _LOGGER.exception("Impossible de lire l'historique horaire électricité")
        connection.send_error(msg["id"], "history_unavailable", "L'historique horaire est momentanément indisponible.")
        return
    connection.send_result(msg["id"], response)

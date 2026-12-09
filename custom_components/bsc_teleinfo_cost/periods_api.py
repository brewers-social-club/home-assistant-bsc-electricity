"""Permission-checked archived hourly, daily and monthly cost views."""

from __future__ import annotations

import logging

import probatio

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .hourly_api import (
    DEVICE_SCHEMA, HourlyDataError, _can_read, _native_devices, _select_entry,
    prepare_devices,
)
from .periods import add_subscription_costs, aggregate_hours, project_hours, scope_dates

_LOGGER = logging.getLogger(__name__)
_DATA_KEY = f"{DOMAIN}_periods_api"


@callback
def async_setup(hass: HomeAssistant) -> None:
    if _DATA_KEY in hass.data:
        return
    hass.data[_DATA_KEY] = True
    websocket_api.async_register_command(hass, ws_periods)


def prepare_archive_devices(hass, user, requested, archive):
    """Old valid observations remain usable during a current sensor outage."""
    devices, _, warnings = prepare_devices(hass, user, requested)
    for device in devices:
        if device.get("reason") in {"entity_unavailable", "not_cumulative_energy"} and archive.known_source(device["id"]):
            device.update(supported=True, archived_only=True)
            device.pop("reason", None)
            warning = f"{device['name']} : un capteur d'énergie cumulée en Wh, kWh ou MWh avec historique brut est nécessaire."
            warnings = [message for message in warnings if message != warning]
    return devices, warnings


def resolve_subscription_sources(hass, entry):
    """Fixed-charge access is separate from permissions for consumption."""
    registry = er.async_get(hass)
    sources = [
        registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{suffix}")
        for suffix in ("cout_abonnement_ttc", "abonnement_mensuel_ttc")
    ]
    return sources if all(sources) else []


def _project_and_aggregate(aggregation, selected_date, now, hours, devices, subscription):
    projected = project_hours(hours, devices)
    analyzed = aggregate_hours(aggregation, selected_date, now, projected, devices)
    return add_subscription_costs(analyzed, now, subscription)


async def async_build_response(hass: HomeAssistant, user, msg):
    aggregation = msg.get("aggregation", "hour")
    try:
        first, last = scope_dates(aggregation, msg["date"])
    except (ValueError, TypeError, KeyError) as error:
        raise HourlyDataError("invalid_date", "Choisissez une date valide au format AAAA-MM-JJ et une vue heure, jour ou mois.") from error
    entry, sources, selection = _select_entry(hass, user, msg.get("entry_id"))
    if selection is not None:
        return selection
    manager = entry.runtime_data
    archive = getattr(manager, "archive", None)
    if archive is None:
        raise HourlyDataError("archive_unavailable", "L'archive des coûts n'est pas disponible. Vérifiez les journaux BSC Électricité puis rechargez l'intégration ; le suivi cumulé reste indépendant.")
    requested = msg.get("devices", "energy")
    if requested == "energy":
        requested, warnings = await _native_devices(hass)
    else:
        warnings = []
    devices, device_warnings = prepare_archive_devices(hass, user, requested, archive)
    warnings.extend(device_warnings)
    if not _can_read(user, list(sources.values())):
        raise HourlyDataError("unauthorized", "L'accès aux capteurs nécessaires n'est pas autorisé.")
    warnings.extend(await archive.async_register_sources(devices))
    archive.schedule_current_if_due(first, last)
    hours = await archive.async_get_hours(first, last, devices)
    now = dt_util.utcnow()
    fixed_sources = resolve_subscription_sources(hass, entry)
    can_read_subscription = bool(fixed_sources) and _can_read(user, fixed_sources)
    subscription = manager.ledger.subscription_snapshot() if can_read_subscription else None
    analyzed = await hass.async_add_executor_job(
        _project_and_aggregate, aggregation, msg["date"], now, hours, devices, subscription,
    )
    # A permission revocation during storage/executor I/O also takes effect.
    required = list(sources.values()) + [device["id"] for device in devices]
    if can_read_subscription:
        required.extend(fixed_sources)
    if not _can_read(user, required):
        raise HourlyDataError("unauthorized", "L'accès aux capteurs nécessaires n'est plus autorisé.")
    response = {
        "schema_version": 1, "entry_id": entry.entry_id,
        "title": manager.config.get("name", entry.title), "date": msg["date"],
        "time_zone": "Europe/Paris", "offset_minutes": 6,
        "allocation_method": "dominant_overlap", "tariff_source": "configured_calendar",
        "generated_at": now.isoformat(), "devices": devices,
        "tracking_status": {"ready": manager.ledger.ready},
        "archive": archive.metadata(),
        **analyzed,
    }
    response["warnings"] = warnings + analyzed.get("warnings", [])
    if not can_read_subscription:
        response["warnings"].append("L'abonnement n'est pas disponible pour cette vue ; le total connu peut être incomplet.")
    if response["archive"].get("latest_error"):
        response["warnings"].append(response["archive"]["latest_error"])
    return response


@websocket_api.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/periods",
        probatio.Required("date"): probatio.All(str, probatio.Match(r"^\d{4}-\d{2}-\d{2}$")),
        probatio.Optional("aggregation", default="hour"): probatio.In(["hour", "day", "month"]),
        probatio.Optional("entry_id"): probatio.All(str, probatio.Length(min=1, max=128)),
        probatio.Optional("devices", default="energy"): probatio.Any(
            "energy", probatio.All([DEVICE_SCHEMA], probatio.Length(max=30))
        ),
    }
)
@websocket_api.async_response
async def ws_periods(hass, connection, msg):
    try:
        response = await async_build_response(hass, connection.user, msg)
    except HourlyDataError as error:
        connection.send_error(msg["id"], error.code, str(error))
        return
    except Exception:
        _LOGGER.exception("Impossible de lire l'archive des coûts électricité")
        connection.send_error(msg["id"], "archive_unavailable", "L'archive est momentanément indisponible ; vérifiez les journaux BSC Électricité. Les données existantes sont conservées.")
        return
    connection.send_result(msg["id"], response)

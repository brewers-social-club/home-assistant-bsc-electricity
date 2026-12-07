"""Event-driven state manager; one atomic ledger saved at fixed intervals."""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import timedelta
from decimal import Decimal
import logging

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DEFAULTS, DOMAIN, PERIODS
from .core import Ledger, decode_period, parse_power
from .tariff_calendar import CALENDAR_DEFAULTS, TariffCalendar

_LOGGER = logging.getLogger(__name__)


class CostManager:
    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        self.config = {**DEFAULTS, **CALENDAR_DEFAULTS, **entry.data, **entry.options}
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self.ledger: Ledger
        self.period = None
        self.period_source = "unavailable"
        self.calendar = None
        self.power_kw = None
        self.mean_rate_ttc = None
        self._listeners = set()
        self._unsubscribers = []
        self._lock = asyncio.Lock()
        self._stopped = False
        self._dirty = False
        self._last_saved = 0.0
        self._was_ready = False
        self._samples = deque(maxlen=600)

    async def async_start(self):
        if self.config.get("period_format") == "calendar":
            try:
                self.calendar = TariffCalendar.from_config(self.config)
            except (ValueError, KeyError, TypeError) as error:
                raise ConfigEntryError("Le calendrier distributeur est invalide. Vérifiez les dates et horaires dans les options.") from error
        try:
            self.ledger = Ledger(self.config, await self.store.async_load())
        except (ValueError, KeyError, TypeError) as error:
            raise ConfigEntryError("Le suivi enregistré est invalide. Il est conservé pour éviter de perdre l'historique.") from error
        sources = {self.config[f"index_{p.lower()}"] for p in PERIODS}
        sources.update(self.config[key] for key in ("period_entity", "power_entity") if self.config.get(key))
        # An initial write failure must not leave listeners behind on setup retry.
        self._update()
        await self._save()
        self._unsubscribers = [
            async_track_state_change_event(self.hass, list(sources), self._on_source),
            async_track_time_interval(self.hass, self._on_tick, timedelta(seconds=10)),
            self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._on_stop),
        ]
        # Catch source changes received while the initial file write was pending.
        self._update()

    def _source_identity(self, entity_id):
        registered = er.async_get(self.hass).async_get(entity_id)
        if registered:
            return f"{entity_id}|{registered.platform}|{registered.unique_id}"
        return entity_id

    @callback
    def _on_source(self, event):
        if not self._stopped:
            self._update()

    async def _on_tick(self, now):
        if self._stopped:
            return
        self._update()
        # Fixed interval, not a delay-save debounce restarted by every TIC frame.
        if now.timestamp() - self._last_saved >= 60:
            await self._save()

    async def _on_stop(self, event):
        await self.async_stop()

    @callback
    def _update(self):
        now = dt_util.utcnow()
        for period in PERIODS:
            entity_id = self.config[f"index_{period.lower()}"]
            state = self.hass.states.get(entity_id)
            # last_reported remains current even when a register has not moved.
            # Do not replace observation time with now for a cached stale state.
            observed_at = getattr(state, "last_reported", now) if state is not None else now
            self.ledger.observe(
                period,
                state.state if state is not None else None,
                state.attributes.get("unit_of_measurement") if state is not None else None,
                self._source_identity(entity_id),
                observed_at,
            )
        self.ledger.accrue_fixed(now, self.hass.config.time_zone)
        if self.calendar is not None:
            # The calendar only supplies the displayed current period. The
            # four meter registers above remain the basis for every energy cost.
            self.period = self.calendar.period_at(now)
            self.period_source = "calendar"
        else:
            period_state = self.hass.states.get(self.config.get("period_entity", ""))
            mapping = {i: self.config.get(f"index{i}_period") for i in range(1, 5)}
            self.period = decode_period(
                period_state.state if period_state is not None else None,
                self.config.get("period_format", "none"), mapping,
            )
            self.period_source = "meter" if self.period is not None else "unavailable"
        power_state = self.hass.states.get(self.config.get("power_entity", ""))
        self.power_kw = parse_power(
            power_state.state if power_state is not None else None,
            power_state.attributes.get("unit_of_measurement") if power_state is not None else None,
        )
        if not self.ledger.ready or not self._was_ready:
            self._samples.clear()
        self._was_ready = self.ledger.ready
        self.mean_rate_ttc = None
        if self.ledger.ready:
            timestamp = now.timestamp()
            sample = (timestamp, self.ledger.cost_ttc)
            # Keep the anchor stable under rapid TIC events (< 1 s apart).
            if not self._samples or timestamp - self._samples[-1][0] >= 1:
                self._samples.append(sample)
            while len(self._samples) > 1 and timestamp - self._samples[0][0] > 300:
                self._samples.popleft()
            elapsed = timestamp - self._samples[0][0]
            if elapsed >= 60:
                self.mean_rate_ttc = (self.ledger.cost_ttc - self._samples[0][1]) * Decimal("3600") / Decimal(str(elapsed))
        self._dirty = True
        for listener in tuple(self._listeners):
            listener()

    @callback
    def subscribe(self, listener):
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    async def _save(self):
        async with self._lock:
            if not self._dirty:
                return
            snapshot = self.ledger.snapshot()
            self._dirty = False
            try:
                await self.store.async_save(snapshot)
            except Exception:
                self._dirty = True
                _LOGGER.exception("Échec de sauvegarde du suivi électricité; nouvel essai au prochain intervalle")
                raise
            self._last_saved = dt_util.utcnow().timestamp()

    async def async_flush(self):
        if not self._stopped:
            self._update()
            await self._save()

    async def async_stop(self):
        if self._stopped:
            return
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        self._update()
        self._stopped = True
        await self._save()

    async def async_rebase(self, period):
        entity_id = self.config[f"index_{period.lower()}"]
        state = self.hass.states.get(entity_id)
        if state is None or not self.ledger.rebase(
            period, state.state, state.attributes.get("unit_of_measurement"),
            self._source_identity(entity_id), getattr(state, "last_reported", dt_util.utcnow()),
        ):
            raise HomeAssistantError("L'index doit être disponible et exprimé en Wh, kWh ou MWh.")
        self._samples.clear()
        self._update()
        await self._save()

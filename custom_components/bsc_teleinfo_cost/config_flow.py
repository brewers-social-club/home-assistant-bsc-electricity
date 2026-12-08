"""Configure local seasonal electricity accounting from existing HA sensors."""

from __future__ import annotations

import math
import re
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import DEFAULTS, DOMAIN, PERIODS
from .tariff_calendar import CALENDAR_DEFAULTS, validate_calendar_config

INDEX_KEYS = ("index_hph", "index_hch", "index_hpb", "index_hcb")
MAPPING_KEYS = tuple(f"index{i}_period" for i in range(1, 5))
PERIOD_FORMATS = (
    "none", "label", "stge_hex", "stge_decimal", "distributor_index", "calendar"
)
ENERGY_UNITS = {"Wh", "kWh", "MWh"}
POWER_UNITS = {"W", "kW"}
UNKNOWN_STATES = {STATE_UNAVAILABLE, STATE_UNKNOWN}

RATE_KEYS = (
    "supply", "guarantees", "obligations",
    "distribution_hph", "distribution_hch", "distribution_hpb", "distribution_hcb",
    "subscription_supply", "subscription_distribution", "excise", "vat", "cta",
)
RATE_DEFAULTS: dict[str, float] = {key: DEFAULTS[key] for key in RATE_KEYS}


def _initial_values(entry: config_entries.ConfigEntry | None = None) -> dict[str, Any]:
    """Return complete values; options always override original entry data."""
    values: dict[str, Any] = {**DEFAULTS, **CALENDAR_DEFAULTS}
    if entry is not None:
        values.update(entry.data)
        values.update(entry.options)
    return values


def _entity_selector() -> selector.EntitySelector:
    return selector.EntitySelector(
        selector.EntitySelectorConfig(filter={"domain": "sensor"})
    )


def _user_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required("name", default=DEFAULTS["name"]): selector.TextSelector(),
            **{vol.Required(key): _entity_selector() for key in INDEX_KEYS},
            vol.Optional("power_entity"): _entity_selector(),
        }
    )


def _period_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required("period_format", default=DEFAULTS["period_format"]): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=list(PERIOD_FORMATS),
                    mode=selector.SelectSelectorMode.DROPDOWN,
                    translation_key="period_format",
                )
            ),
            vol.Optional("period_entity"): _entity_selector(),
        }
    )


def _mapping_schema() -> vol.Schema:
    # A new entry deliberately has no mapping defaults. EASD01 is not silently
    # assumed to be HPH: this association must be checked against the meter.
    return vol.Schema(
        {
            vol.Required(key): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=list(PERIODS), mode=selector.SelectSelectorMode.DROPDOWN
                )
            )
            for key in MAPPING_KEYS
        }
    )


def _calendar_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(key, default=value): (
                selector.TextSelector()
                if key in {"low_season_start", "high_season_start"}
                else selector.TimeSelector()
            )
            for key, value in CALENDAR_DEFAULTS.items()
        }
    )


def _rates_schema() -> vol.Schema:
    fields: dict[Any, Any] = {}
    for key, default in RATE_DEFAULTS.items():
        config: dict[str, Any] = {
            "min": 0,
            # HA rejects numeric steps below 0.001. Allow arbitrary precision
            # so contract prices keep all five decimals without rounding.
            "step": "any",
            "mode": selector.NumberSelectorMode.BOX,
            "unit_of_measurement": "EUR/kWh",
        }
        if key in {"vat", "cta"}:
            config.update(max=100, step=0.01, unit_of_measurement="%")
        elif key.startswith("subscription_"):
            config.update(step=0.01, unit_of_measurement="EUR/month")
        fields[vol.Required(key, default=default)] = selector.NumberSelector(config)
    return vol.Schema(fields)


class _FlowSteps:
    """Shared config/options steps; the host supplies HA's flow methods."""

    _values: dict[str, Any] | None = None

    def _ensure_values(self) -> dict[str, Any]:
        if self._values is None:
            self._values = _initial_values()
        return self._values

    def _show(
        self,
        step_id: str,
        schema: vol.Schema,
        errors: dict[str, str],
        submitted: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        values = {**self._ensure_values(), **(submitted or {})}
        if submitted is not None:
            if step_id == "user":
                values["power_entity"] = submitted.get("power_entity") or ""
            elif step_id == "period":
                values["period_entity"] = submitted.get("period_entity") or ""
        # Empty strings clear optional entity selections in persisted options,
        # but are not valid suggestions for an entity picker.
        suggestions = {key: value for key, value in values.items() if value != ""}
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggestions),
            errors=errors,
        )

    def _validate_numeric_entity(
        self, entity_id: Any, supported_units: set[str], unit_error: str
    ) -> str | None:
        if not isinstance(entity_id, str) or not entity_id.startswith("sensor."):
            return "entity_not_found"
        state = self.hass.states.get(entity_id)
        if state is None:
            return "entity_not_found"
        if state.attributes.get("unit_of_measurement") not in supported_units:
            return unit_error
        if state.state in UNKNOWN_STATES:
            return None
        try:
            value = float(state.state)
        except (ValueError, TypeError):
            return "invalid_numeric_state"
        if not math.isfinite(value) or value < 0:
            return "invalid_numeric_state"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        errors: dict[str, str] = {}
        values = self._ensure_values()
        if user_input is not None:
            name = str(user_input.get("name", "")).strip()
            if not name:
                errors["name"] = "name_required"
            selected: list[str] = []
            for key in INDEX_KEYS:
                entity_id = user_input.get(key)
                error = self._validate_numeric_entity(
                    entity_id, ENERGY_UNITS, "invalid_energy_unit"
                )
                if error:
                    errors[key] = error
                elif entity_id in selected:
                    errors[key] = "duplicate_index"
                if isinstance(entity_id, str):
                    selected.append(entity_id)
            power_entity = user_input.get("power_entity") or ""
            if power_entity:
                error = self._validate_numeric_entity(
                    power_entity, POWER_UNITS, "invalid_power_unit"
                )
                if error:
                    errors["power_entity"] = error
            if not errors:
                values.update(user_input)
                values["name"] = name
                values["power_entity"] = power_entity
                return await self.async_step_period()
        return self._show("user", _user_schema(), errors, user_input)

    async def async_step_period(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        errors: dict[str, str] = {}
        values = self._ensure_values()
        if user_input is not None:
            period_format = user_input.get("period_format", "none")
            entity_id = user_input.get("period_entity") or ""
            if period_format not in PERIOD_FORMATS:
                errors["period_format"] = "invalid_period_format"
            elif period_format not in {"none", "calendar"}:
                if not entity_id:
                    errors["period_entity"] = "period_entity_required"
                elif not isinstance(entity_id, str) or not entity_id.startswith("sensor."):
                    errors["period_entity"] = "entity_not_found"
                elif (state := self.hass.states.get(entity_id)) is None:
                    errors["period_entity"] = "entity_not_found"
                elif state.state not in UNKNOWN_STATES:
                    raw = str(state.state).strip()
                    if period_format == "label":
                        if raw.upper() not in PERIODS:
                            errors["period_entity"] = "invalid_period_label"
                    else:
                        try:
                            if period_format == "stge_hex":
                                if not re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,8}", raw):
                                    raise ValueError
                                number = int(raw, 16)
                            else:
                                if not re.fullmatch(r"[0-9]+", raw):
                                    raise ValueError
                                number = int(raw, 10)
                            if period_format == "distributor_index":
                                if number not in (1, 2, 3, 4):
                                    raise ValueError
                            elif not 0 <= number <= 0xFFFFFFFF:
                                raise ValueError
                        except ValueError:
                            errors["period_entity"] = "invalid_period_value"
            if not errors:
                values["period_format"] = period_format
                values["period_entity"] = (
                    entity_id if period_format not in {"none", "calendar"} else ""
                )
                if period_format == "calendar":
                    return await self.async_step_calendar()
                if period_format in {"stge_hex", "stge_decimal", "distributor_index"}:
                    return await self.async_step_mapping()
                return await self.async_step_calendar()
        return self._show("period", _period_schema(), errors, user_input)

    async def async_step_mapping(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        errors: dict[str, str] = {}
        values = self._ensure_values()
        if user_input is not None:
            selected: list[str] = []
            for key in MAPPING_KEYS:
                period = user_input.get(key)
                if period not in PERIODS:
                    errors[key] = "invalid_mapping"
                elif period in selected:
                    errors[key] = "duplicate_mapping"
                if isinstance(period, str):
                    selected.append(period)
            if not errors:
                values.update({key: user_input[key] for key in MAPPING_KEYS})
                # The hourly chart uses the verified distributor schedule even
                # when the live price continues to follow the TIC register.
                return await self.async_step_calendar()
        return self._show("mapping", _mapping_schema(), errors, user_input)

    async def async_step_calendar(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        errors: dict[str, str] = {}
        values = self._ensure_values()
        if user_input is not None:
            calendar = {
                key: user_input.get(key, values.get(key, default))
                for key, default in CALENDAR_DEFAULTS.items()
            }
            errors = validate_calendar_config(calendar)
            if not errors:
                values.update(calendar)
                return await self.async_step_rates()
        return self._show("calendar", _calendar_schema(), errors, user_input)

    async def async_step_rates(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        errors: dict[str, str] = {}
        values = self._ensure_values()
        if user_input is not None:
            rates: dict[str, float] = {}
            for key in RATE_DEFAULTS:
                try:
                    value = float(user_input[key])
                    if not math.isfinite(value) or value < 0:
                        raise ValueError
                    if key in {"vat", "cta"} and value > 100:
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    errors[key] = "invalid_rate"
                else:
                    rates[key] = value
            if not errors:
                values.update(rates)
                return self.async_create_entry(title=values["name"], data=dict(values))
        return self._show("rates", _rates_schema(), errors, user_input)


class BSCTeleinfoCostConfigFlow(_FlowSteps, config_entries.ConfigFlow, domain=DOMAIN):
    """Set up BSC Électricité 4 saisons through the user interface."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> BSCTeleinfoCostOptionsFlow:
        return BSCTeleinfoCostOptionsFlow()


class BSCTeleinfoCostOptionsFlow(_FlowSteps, config_entries.OptionsFlow):
    """Edit all settings; the integration's listener applies the update."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self._values = _initial_values(self.config_entry)
        return await self.async_step_user(user_input)

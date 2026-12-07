"""Read-only sensors for electricity prices, energy, and costs."""

from dataclasses import dataclass
from typing import Callable

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN, NAME, PERIODS, VERSION
from .tariff_calendar import CALENDAR_TIME_ZONE


@dataclass(frozen=True)
class Definition:
    key: str
    name: str
    value: Callable
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    digits: int = 5
    accounting: bool = False
    enabled: bool = True


MONEY = SensorDeviceClass.MONETARY
TOTAL = SensorStateClass.TOTAL
MEASUREMENT = SensorStateClass.MEASUREMENT


def definitions():
    items = [
        Definition("periode", "Période distributeur", lambda m: m.period, device_class=SensorDeviceClass.ENUM),
        Definition("prix_actuel_htt", "Prix actuel HTT", lambda m: m.ledger.tariff.unit_htt(m.period) if m.period else None, "EUR/kWh", state_class=MEASUREMENT),
        Definition("prix_actuel_ttc", "Prix actuel TTC estimé", lambda m: m.ledger.tariff.unit_ttc(m.period) if m.period else None, "EUR/kWh", state_class=MEASUREMENT),
        Definition("energie_suivie", "Énergie suivie", lambda m: m.ledger.total_energy, "kWh", SensorDeviceClass.ENERGY, TOTAL, 3, True),
        Definition("cout_consommation_htt", "Coût consommation HTT", lambda m: m.ledger.cost_htt, "EUR", MONEY, TOTAL, 2, True),
        Definition("cout_consommation_ttc", "Coût consommation TTC estimé", lambda m: m.ledger.cost_ttc, "EUR", MONEY, TOTAL, 2, True),
        Definition("cout_abonnement_htt", "Coût abonnement HTT cumulé", lambda m: m.ledger.fixed_htt, "EUR", MONEY, TOTAL, 2),
        Definition("cout_abonnement_ttc", "Coût abonnement TTC cumulé estimé", lambda m: m.ledger.fixed_ttc, "EUR", MONEY, TOTAL, 2),
        Definition("cout_total_htt", "Coût total HTT", lambda m: m.ledger.cost_htt + m.ledger.fixed_htt, "EUR", MONEY, TOTAL, 2, True),
        Definition("cout_total_ttc", "Coût total TTC estimé", lambda m: m.ledger.cost_ttc + m.ledger.fixed_ttc, "EUR", MONEY, TOTAL, 2, True),
        Definition("abonnement_mensuel_htt", "Abonnement mensuel HTT", lambda m: m.ledger.tariff.monthly_htt(), "EUR/mois", digits=2),
        Definition("abonnement_mensuel_ttc", "Abonnement mensuel TTC estimé", lambda m: m.ledger.tariff.monthly_ttc(), "EUR/mois", digits=2),
        Definition("cout_horaire_ttc", "Coût horaire instantané TTC estimé", lambda m: m.power_kw * m.ledger.tariff.unit_ttc(m.period) if m.power_kw is not None and m.period else None, "EUR/h", state_class=MEASUREMENT, digits=2),
        Definition("cout_horaire_moyen_ttc", "Coût horaire moyen sur 5 min TTC estimé", lambda m: m.mean_rate_ttc, "EUR/h", state_class=MEASUREMENT, digits=2),
        Definition("diagnostic", "État du suivi", lambda m: "ok" if m.ledger.ready else "à vérifier"),
    ]
    for period in PERIODS:
        lower = period.lower()
        items.extend([
            Definition(f"prix_{lower}_htt", f"Prix {period} HTT", lambda m, p=period: m.ledger.tariff.unit_htt(p), "EUR/kWh", state_class=MEASUREMENT),
            Definition(f"prix_{lower}_ttc", f"Prix {period} TTC estimé", lambda m, p=period: m.ledger.tariff.unit_ttc(p), "EUR/kWh", state_class=MEASUREMENT),
            Definition(f"energie_{lower}", f"Énergie suivie {period}", lambda m, p=period: m.ledger.records[p]["energy"], "kWh", SensorDeviceClass.ENERGY, TOTAL, 3, True, False),
            Definition(f"cout_{lower}_ttc", f"Coût {period} TTC estimé", lambda m, p=period: m.ledger.records[p]["cost_ttc"], "EUR", MONEY, TOTAL, 2, True, False),
        ])
    return items


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(CostSensor(entry.runtime_data, definition) for definition in definitions())


class CostSensor(SensorEntity):
    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, manager, definition):
        self.manager = manager
        self.definition = definition
        self._attr_name = definition.name
        self._attr_unique_id = f"{manager.entry.entry_id}_{definition.key}"
        self._attr_native_unit_of_measurement = definition.unit
        self._attr_device_class = definition.device_class
        self._attr_state_class = definition.state_class
        self._attr_suggested_display_precision = definition.digits
        self._attr_entity_registry_enabled_default = definition.enabled
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, manager.entry.entry_id)},
            name=manager.config["name"], manufacturer="Brewers Social Club",
            model=NAME, sw_version=VERSION,
        )
        # Stable, readable suggestions for dashboard examples; user may rename.
        self.entity_id = f"sensor.bsc_electricite_{definition.key}"
        if definition.key == "periode":
            self._attr_options = list(PERIODS)
            self._attr_icon = "mdi:calendar-clock"
        elif definition.key == "diagnostic":
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_icon = "mdi:information-outline"
        elif definition.device_class != SensorDeviceClass.ENERGY:
            self._attr_icon = "mdi:currency-eur"

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.manager.subscribe(self.async_write_ha_state))

    @property
    def available(self):
        if self.definition.accounting and not self.manager.ledger.initialized:
            return False
        return self.definition.value(self.manager) is not None

    @property
    def native_value(self):
        value = self.definition.value(self.manager)
        # Preserve precision in recorded states. Display rounding is independent.
        if value is not None and not isinstance(value, str):
            return round(float(value), 9)
        return value

    @property
    def extra_state_attributes(self):
        period_attributes = {
            "period_source": self.manager.period_source,
            "calendar_estimate": self.manager.calendar is not None,
        }
        if self.manager.calendar is not None:
            period_attributes["calendar_time_zone"] = CALENDAR_TIME_ZONE
        if self.definition.key in {"periode", "prix_actuel_htt", "prix_actuel_ttc", "cout_horaire_ttc"}:
            return period_attributes
        if self.definition.key == "diagnostic":
            return {
                **period_attributes,
                "index_status": {p: r["status"] for p, r in self.manager.ledger.records.items()},
                "last_observations": {p: r["last_at"] for p, r in self.manager.ledger.records.items()},
                "notes": list(self.manager.ledger.notes),
                "period_input": self.manager.config.get("period_format", "none"),
                "current_period_available": self.manager.period is not None,
                "taxes_are_configurable_estimates": True,
            }
        if self.definition.accounting:
            return {
                "suivi_depuis": self.manager.ledger.started_at,
                "donnees_completes": self.manager.ledger.ready,
                "abonnement_inclus": self.definition.key.startswith("cout_total_"),
            }
        return None

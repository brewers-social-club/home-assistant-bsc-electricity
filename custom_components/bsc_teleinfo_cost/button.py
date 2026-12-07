"""Optional explicit recovery after a real meter replacement or reset."""

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN, PERIODS


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(RebaseButton(entry.runtime_data, period) for period in PERIODS)


class RebaseButton(ButtonEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:counter"

    def __init__(self, manager, period):
        self.manager = manager
        self.period = period
        self._attr_unique_id = f"{manager.entry.entry_id}_rebase_{period.lower()}"
        self._attr_name = f"Accepter le nouvel index {period}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, manager.entry.entry_id)})

    async def async_press(self):
        await self.manager.async_rebase(self.period)

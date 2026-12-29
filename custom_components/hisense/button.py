from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .entity import HisenseEntity


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinators = hass.data[DOMAIN][config_entry.entry_id]
    async_add_entities(
        entity
        for coordinator in coordinators.values()
        for entity in (
            HisenseUpdateButton(coordinator),
            HisenseRefreshTokenButton(coordinator),
        )
    )


class HisenseUpdateButton(HisenseEntity, ButtonEntity):
    _attr_translation_key = "force_update"

    def __init__(self, coordinator):
        super().__init__(coordinator, "force_update_button", "force_update")
        self._attr_icon = "mdi:refresh"
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_press(self):
        await self.coordinator.async_request_refresh()
        if not self.coordinator.last_update_success:
            raise HomeAssistantError("Failed to refresh Hisense device status")


class HisenseRefreshTokenButton(HisenseEntity, ButtonEntity):
    _attr_translation_key = "refresh_token"

    def __init__(self, coordinator):
        super().__init__(coordinator, "refresh_token", "refresh_token")
        self._attr_icon = "mdi:refresh"
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_press(self):
        if not await self.client.refresh():
            raise HomeAssistantError("Failed to refresh Hisense access token")

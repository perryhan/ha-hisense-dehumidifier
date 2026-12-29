from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .entity import HisenseEntity
from .profiles import POWER


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinators = hass.data[DOMAIN][config_entry.entry_id]
    async_add_entities(
        DehumidifierPowerSwitch(coordinator)
        for coordinator in coordinators.values()
    )


class DehumidifierPowerSwitch(HisenseEntity, SwitchEntity):
    """Power switch for a verified Hisense dehumidifier."""

    _attr_translation_key = "dehumidifier_power"

    def __init__(self, coordinator):
        super().__init__(coordinator, "dehumidifier_power", "power")
        self._attr_icon = "mdi:power"

    @property
    def available(self) -> bool:
        return super().available and self.status.get("water_tank_full", False) is False and self.client.supports_command(POWER)

    @property
    def is_on(self):
        return self.status.get("power_on", False)

    def _require_power_command(self) -> None:
        if not self.client.supports_command(POWER):
            raise HomeAssistantError(
                "This Hisense dehumidifier identity is read-only until power control is verified"
            )

    async def async_turn_on(self):
        self._require_power_command()
        if self.status.get("water_tank_full", False):
            raise HomeAssistantError("水箱已满，请先倒水后再开机")
        result = await self.client.turn_on()
        code = getattr(self.client, "last_command_result_code", None)
        if result:
            # 电源状态以云端回读为准；仅在回包未同步时保留乐观状态。
            self.coordinator.data["power_on"] = True
            self.coordinator.async_set_updated_data(self.coordinator.data)
            return
        if code == 1005:
            raise HomeAssistantError("打开海信除湿机失败：设备离线或断电（云端返回 1005），请确认设备已通电并联网")
        raise HomeAssistantError(f"打开海信除湿机失败（resultCode={code}）")

    async def async_turn_off(self):
        self._require_power_command()
        result = await self.client.turn_off()
        code = getattr(self.client, "last_command_result_code", None)
        if result:
            self.coordinator.data["power_on"] = False
            self.coordinator.async_set_updated_data(self.coordinator.data)
            return
        if code == 1005:
            raise HomeAssistantError("关闭海信除湿机失败：设备离线或断电（云端返回 1005），请确认设备已通电并联网")
        raise HomeAssistantError(f"关闭海信除湿机失败（resultCode={code}）")

from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .entity import HisenseEntity

import logging

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinators = hass.data[DOMAIN][config_entry.entry_id]
    ac_coordinators = [
        c for c in coordinators.values() if c.device_type == "空调"
    ]
    entities = [AcScreenSwitch(coordinator) for coordinator in ac_coordinators]
    async_add_entities(entities)
    entities = [AuxHeatSwitch(coordinator) for coordinator in ac_coordinators]
    async_add_entities(entities)

    # 除湿机：电源开关（第一阶段核心功能，使用通用 onAndOff 命令）
    dehumidifier_coordinators = [
        c for c in coordinators.values() if c.device_type == "除湿机"
    ]
    entities = [DehumidifierPowerSwitch(coordinator) for coordinator in dehumidifier_coordinators]
    async_add_entities(entities)


class AcScreenSwitch(HisenseEntity, SwitchEntity):
    _attr_translation_key = "screen_panel"

    def __init__(self, coordinator):
        super().__init__(coordinator, "screen", "screen")
        self._attr_icon = "mdi:clock-digital"

    @property
    def is_on(self):
        return self.status.get("screen_on", True)

    async def async_turn_on(self):
        _LOGGER.debug(f"Turning on screen for {self._attr_unique_id}")
        if await self.client.send_logic_command(41, 1):
            self.coordinator.async_update_from_client()
            return
        raise HomeAssistantError("Failed to turn on Hisense AC screen")

    async def async_turn_off(self):
        _LOGGER.debug(f"Turning off screen for {self._attr_unique_id}")
        if await self.client.send_logic_command(41, 0):
            self.coordinator.async_update_from_client()
            return
        raise HomeAssistantError("Failed to turn off Hisense AC screen")


class AuxHeatSwitch(HisenseEntity, SwitchEntity):
    _attr_translation_key = "auxiliary_heat"

    def __init__(self, coordinator):
        super().__init__(coordinator, "aux_heat", "aux_heat")
        self._attr_icon = "mdi:heating-coil"

    @property
    def is_on(self):
        return self.status.get("aux_heat", False)

    async def async_turn_on(self):
        if await self.client.send_logic_command(28, 1):
            self.coordinator.async_update_from_client()
            return
        raise HomeAssistantError("Failed to turn on Hisense AC auxiliary heat")

    async def async_turn_off(self):
        if await self.client.send_logic_command(28, 0):
            self.coordinator.async_update_from_client()
            return
        raise HomeAssistantError("Failed to turn off Hisense AC auxiliary heat")


class DehumidifierPowerSwitch(HisenseEntity, SwitchEntity):
    """除湿机电源开关。

    第一阶段：电源通断使用海信通用 onAndOff 命令，应可直接生效。
    状态（is_on）目前基于 power_on 字段，该字段准确索引待第二阶段确认；
    在此之前，开关动作成功后乐观更新本地状态，保证开关显示与命令一致。
    """

    _attr_translation_key = "dehumidifier_power"

    def __init__(self, coordinator):
        super().__init__(coordinator, "dehumidifier_power", "power")
        self._attr_icon = "mdi:power"

    @property
    def is_on(self):
        return self.status.get("power_on", False)

    @property
    def available(self) -> bool:
        # 水箱满（云端 index[18]=1）时设备本身禁止运行，实体置为不可用并给出提示
        return not self.status.get("water_tank_full", False)

    async def async_turn_on(self):
        if self.status.get("water_tank_full", False):
            raise HomeAssistantError("水箱已满，请先倒水后再开机")
        _LOGGER.warning("DEHUM switch turn_on CALLED")
        result = await self.client.turn_on()
        code = getattr(self.client, "last_command_result_code", None)
        _LOGGER.warning("DEHUM switch turn_on result=%s resultCode=%s", result, code)
        if result:
            # 乐观更新：power_on 真实索引待第二阶段确认，先按命令结果置位
            self.coordinator.data["power_on"] = True
            self.coordinator.async_set_updated_data(self.coordinator.data)
            return
        if code == 1005:
            raise HomeAssistantError("打开海信除湿机失败：设备离线或断电（云端返回 1005），请确认设备已通电并联网")
        raise HomeAssistantError(f"打开海信除湿机失败（resultCode={code}）")

    async def async_turn_off(self):
        _LOGGER.warning("DEHUM switch turn_off CALLED")
        result = await self.client.turn_off()
        code = getattr(self.client, "last_command_result_code", None)
        _LOGGER.warning("DEHUM switch turn_off result=%s resultCode=%s", result, code)
        if result:
            self.coordinator.data["power_on"] = False
            self.coordinator.async_set_updated_data(self.coordinator.data)
            return
        if code == 1005:
            raise HomeAssistantError("关闭海信除湿机失败：设备离线或断电（云端返回 1005），请确认设备已通电并联网")
        raise HomeAssistantError(f"关闭海信除湿机失败（resultCode={code}）")

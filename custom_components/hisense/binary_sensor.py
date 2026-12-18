"""除湿机水箱状态二元传感器。"""
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)

from .const import DOMAIN
from .entity import HisenseEntity

# 水箱满/异常：云端状态数组 index[18] 实测 1=水箱满（禁止运行）, 0=正常。
# 取证：用户倒水前快照 idx18=1，倒水后 idx18=0，其余位不变。
DEHUMIDIFIER_BINARY_SENSOR_DESCRIPTIONS: tuple[BinarySensorEntityDescription, ...] = (
    BinarySensorEntityDescription(
        key="water_tank_full",
        translation_key="dehumidifier_water_tank_full",
        device_class=BinarySensorDeviceClass.PROBLEM,
        icon="mdi:water-alert",
    ),
)


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinators = hass.data[DOMAIN][config_entry.entry_id]
    dehumidifier_coordinators = [
        c for c in coordinators.values() if c.device_type == "除湿机"
    ]
    entities = [
        HisenseDehumidifierBinarySensor(coordinator, desc)
        for coordinator in dehumidifier_coordinators
        for desc in DEHUMIDIFIER_BINARY_SENSOR_DESCRIPTIONS
    ]
    async_add_entities(entities)


class HisenseDehumidifierBinarySensor(HisenseEntity, BinarySensorEntity):
    """除湿机二元传感器（水箱状态等）。"""

    entity_description: BinarySensorEntityDescription

    def __init__(self, coordinator, description: BinarySensorEntityDescription):
        super().__init__(coordinator, description.key, description.key, description.icon)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self):
        return bool(self.status.get(self.entity_description.key, False))

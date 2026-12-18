from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import UnitOfTemperature, PERCENTAGE, CONCENTRATION_MICROGRAMS_PER_CUBIC_METER

from .const import DOMAIN
from .entity import HisenseEntity

FRIDGE_SENSOR_DESCRIPTIONS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="refrigerator_set_temperature",
        translation_key="refrigerator_set_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:thermometer",
    ),
    SensorEntityDescription(
        key="freeze_set_temperature",
        translation_key="freeze_set_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:snowflake-thermometer",
    ),
    SensorEntityDescription(
        key="refrigerator_real_temperature",
        translation_key="refrigerator_real_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:thermometer",
    ),
    SensorEntityDescription(
        key="freeze_real_temperature",
        translation_key="freeze_real_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:snowflake-thermometer",
    ),
    SensorEntityDescription(
        key="variation_real_temperature",
        translation_key="variation_real_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:thermometer",
    ),
    SensorEntityDescription(
        key="work_mode",
        translation_key="work_mode",
        icon="mdi:format-list-bulleted",
    ),
    SensorEntityDescription(
        key="variation_mode",
        translation_key="variation_mode",
        icon="mdi:format-list-bulleted",
    ),
    SensorEntityDescription(
        key="ambient_temperature",
        translation_key="ambient_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:thermometer",
    ),
)


DEHUMIDIFIER_SENSOR_DESCRIPTIONS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="current_humidity",
        translation_key="dehumidifier_current_humidity",
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:water-percent",
    ),
    SensorEntityDescription(
        key="pm25",
        translation_key="dehumidifier_pm25",
        native_unit_of_measurement=CONCENTRATION_MICROGRAMS_PER_CUBIC_METER,
        icon="mdi:air-filter",
    ),
    SensorEntityDescription(
        key="target_humidity",
        translation_key="dehumidifier_target_humidity_sensor",
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:water-percent",
    ),
    # 水箱水位：把云端 index[18] 的 0/1 翻译成人能读的「正常 / 已满」。
    # 不做成 binary_sensor，是因为「水箱满 = 正常」这种名字和状态打架很别扭。
    SensorEntityDescription(
        key="water_level",
        translation_key="dehumidifier_water_level",
        device_class=SensorDeviceClass.ENUM,
        options=["正常", "已满"],
        icon="mdi:water-check",
    ),
)


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinators = hass.data[DOMAIN][config_entry.entry_id]
    fridge_coordinators = [
        c for c in coordinators.values() if c.device_type == "冰箱"
    ]
    dehumidifier_coordinators = [
        c for c in coordinators.values() if c.device_type == "除湿机"
    ]

    sensors = [
        HisenseFridgeSensor(coordinator, desc)
        for coordinator in fridge_coordinators
        for desc in FRIDGE_SENSOR_DESCRIPTIONS
    ]

    dehumidifier_sensors = [
        HisenseDehumidifierSensor(coordinator, desc)
        for coordinator in dehumidifier_coordinators
        for desc in DEHUMIDIFIER_SENSOR_DESCRIPTIONS
    ]

    async_add_entities(sensors + dehumidifier_sensors)


class HisenseFridgeSensor(HisenseEntity, SensorEntity):
    entity_description: SensorEntityDescription

    def __init__(self, coordinator, description: SensorEntityDescription):
        super().__init__(
            coordinator,
            description.key,
            description.key,
            description.icon,
        )
        self.entity_description = description

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self):
        return self.status.get(self.entity_description.key)


class HisenseDehumidifierSensor(HisenseEntity, SensorEntity):
    """除湿机传感器实体（湿度、温度、PM2.5 等）。"""

    entity_description: SensorEntityDescription

    def __init__(self, coordinator, description: SensorEntityDescription):
        super().__init__(
            coordinator,
            description.key,
            description.key,
            description.icon,
        )
        self.entity_description = description

    @property
    def available(self) -> bool:
        return True

    @property
    def icon(self) -> str | None:
        # 水满时换成红色感叹号（mdi:alert-circle），正常时是水滴对勾
        if self.entity_description.key == "water_level":
            return "mdi:alert-circle" if self.status.get("water_tank_full") else "mdi:water-check"
        return self.entity_description.icon

    @property
    def native_value(self):
        if self.entity_description.key == "water_level":
            return "已满" if self.status.get("water_tank_full") else "正常"
        return self.status.get(self.entity_description.key)

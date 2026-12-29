from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import PERCENTAGE, CONCENTRATION_MICROGRAMS_PER_CUBIC_METER

from .const import DOMAIN
from .entity import HisenseEntity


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
    async_add_entities(
        HisenseDehumidifierSensor(coordinator, description)
        for coordinator in coordinators.values()
        for description in DEHUMIDIFIER_SENSOR_DESCRIPTIONS
    )


class HisenseDehumidifierSensor(HisenseEntity, SensorEntity):
    """Read-only dehumidifier telemetry entity."""

    entity_description: SensorEntityDescription

    def __init__(self, coordinator, description: SensorEntityDescription):
        super().__init__(coordinator, description.key, description.key, description.icon)
        self.entity_description = description

    @property
    def icon(self) -> str | None:
        if self.entity_description.key == "water_level":
            return "mdi:alert-circle" if self.status.get("water_tank_full") else "mdi:water-check"
        return self.entity_description.icon

    @property
    def native_value(self):
        if self.entity_description.key == "water_level":
            return "已满" if self.status.get("water_tank_full") else "正常"
        return self.status.get(self.entity_description.key)

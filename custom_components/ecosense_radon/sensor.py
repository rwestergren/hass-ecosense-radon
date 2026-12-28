from datetime import datetime, timezone

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from .const import (
    DOMAIN,
    CONF_UNIT,
    UNIT_PCIL,
    UNIT_BQM3,
    RADON_CONCENTRATION_BECQUERELS_PER_CUBIC_METER,
    EPA_CONSIDER_FIXING_HOME,
    EPA_RECOMMEND_FIXING_HOME,
    EPA_CONSIDER_FIXING_HOME_BQ,
    EPA_RECOMMEND_FIXING_HOME_BQ,
    RADON_CONCENTRATION_PICOCURIES_PER_LITER,
    RADON_UNIT_CONVERSION_SCALE,
)

SENSORS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="radon_level",
        name="Radon Level",
        native_unit_of_measurement=RADON_CONCENTRATION_PICOCURIES_PER_LITER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="alert_level",
        name="Alert Level",
    ),
    SensorEntityDescription(
        key="last_measurement_time",
        name="Last Measurement",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensor platform."""
    coordinator: DataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    entities = []
    if coordinator.data:
        for device_data in coordinator.data:
            for description in SENSORS:
                entities.append(
                    EcoSenseRadonSensor(coordinator, device_data, description, entry)
                )

    async_add_entities(entities)


class EcoSenseRadonSensor(CoordinatorEntity, SensorEntity):
    """Represents an EcoSense Radon sensor."""

    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        device_data: dict,
        description: SensorEntityDescription,
        config_entry: ConfigEntry,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._serial_number = device_data["serial_number"]
        self._config_entry = config_entry

        self._attr_unique_id = f"{self._serial_number}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial_number)},
            name=device_data.get("device_name", "EcoSense Radon Monitor"),
            manufacturer="Ecosense",
            model=device_data.get("device_name"),
            sw_version=device_data.get("fw_version"),
        )

    @property
    def _unit(self) -> str:
        """Get the configured unit."""
        # Check options first (for changes after setup), then data, then default
        return self._config_entry.options.get(
            CONF_UNIT, self._config_entry.data.get(CONF_UNIT, UNIT_PCIL)
        )

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit of measurement."""
        if self.entity_description.key == "radon_level":
            if self._unit == UNIT_BQM3:
                return RADON_CONCENTRATION_BECQUERELS_PER_CUBIC_METER
            return RADON_CONCENTRATION_PICOCURIES_PER_LITER
        return self.entity_description.native_unit_of_measurement

    @property
    def icon(self):
        """Return the icon of the sensor."""
        if self.entity_description.key != "alert_level":
            return self.entity_description.icon

        state = self.native_value
        if state == "Green":
            return "mdi:shield-check-outline"
        if state == "Orange":
            return "mdi:shield-alert-outline"
        if state == "Red":
            return "mdi:shield-alert"
        return "mdi:shield-off-outline"

    @property
    def icon_color(self) -> str | None:
        """Return the icon color based on the alert level."""
        if self.entity_description.key != "alert_level":
            return None

        state = self.native_value
        if state == "Green":
            return "green"
        if state == "Orange":
            return "orange"
        if state == "Red":
            return "red"
        return None

    @property
    def extra_state_attributes(self) -> dict:
        """Return extra attributes, including rgb_color for alert_level."""
        if self.entity_description.key != "alert_level":
            return {}

        rgb_map: dict[str, tuple[int, int, int]] = {
            "Green": (0, 200, 83),  # #00c853
            "Orange": (255, 171, 0),  # #ffab00
            "Red": (213, 0, 0),  # #d50000
        }
        rgb = rgb_map.get(self.native_value)
        return {"rgb_color": rgb} if rgb else {}

    @property
    def _device_data(self) -> dict | None:
        """Return this sensor's device data from the coordinator."""
        if not self.coordinator.data:
            return None
        for device in self.coordinator.data:
            if device.get("serial_number") == self._serial_number:
                return device
        return None

    @property
    def native_value(self):
        """Return the state of the sensor."""
        if (device_data := self._device_data) is None:
            return None

        key = self.entity_description.key
        if key == "last_measurement_time":
            raw_time = device_data.get("last_radon_update_time")
            if not isinstance(raw_time, str):
                return None
            try:
                measured_at = datetime.fromisoformat(raw_time.strip())
                if measured_at.tzinfo is None:
                    measured_at = measured_at.replace(tzinfo=timezone.utc)
                return measured_at.astimezone(timezone.utc)
            except (ValueError, OverflowError):
                return None

        if key == "radon_level":
            try:
                value = device_data.get("radon_level")
                # Treat 0 or None as unavailable - device may be initializing
                if not value:
                    return None
                if self._unit == UNIT_PCIL:
                    return round(float(value) / RADON_UNIT_CONVERSION_SCALE, 1)
                else:  # UNIT_BQM3
                    return round(float(value), 1)
            except (ValueError, TypeError):
                return None

        if key == "alert_level":
            try:
                radon_value = device_data.get("radon_level")
                # Treat 0 or None as unavailable - device may be initializing
                if not radon_value:
                    return None
                radon_level = float(radon_value)

                # Convert to the appropriate unit for comparison
                if self._unit == UNIT_PCIL:
                    radon_level = radon_level / RADON_UNIT_CONVERSION_SCALE
                    consider_threshold = EPA_CONSIDER_FIXING_HOME
                    recommend_threshold = EPA_RECOMMEND_FIXING_HOME
                else:  # UNIT_BQM3
                    consider_threshold = EPA_CONSIDER_FIXING_HOME_BQ
                    recommend_threshold = EPA_RECOMMEND_FIXING_HOME_BQ

            except (TypeError, ValueError):
                return None

            if radon_level < consider_threshold:
                return "Green"
            if radon_level < recommend_threshold:
                return "Orange"
            return "Red"

        return device_data.get(key)

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return super().available and self._device_data is not None

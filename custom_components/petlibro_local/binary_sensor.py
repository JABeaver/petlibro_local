"""Binary sensor platform for Petlibro Local integration."""
from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import ATTR_SURPLUS_GRAIN, CONF_SERIAL, DOMAIN
from .coordinator import PetlibroCoordinator
from .entity import PetlibroAttributeEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Petlibro Local binary sensors from a config entry."""
    coordinator: PetlibroCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities([PetlibroLowFoodSensor(entry, coordinator)])


class PetlibroLowFoodSensor(PetlibroAttributeEntity, BinarySensorEntity):
    """The feeder's own low food sensor.

    The feeder reports "surplusGrain": true while there is enough food and
    false when it runs low, so this sensor is on (a problem) when the value is
    false. It knows nothing about the portion counter, which is a separate
    number entity.
    """

    _attr_translation_key = "low_food"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _state_key = ATTR_SURPLUS_GRAIN

    def __init__(
        self, entry: ConfigEntry, coordinator: PetlibroCoordinator
    ) -> None:
        """Initialize the low food sensor."""
        super().__init__(entry, coordinator)
        self._attr_unique_id = f"{entry.data[CONF_SERIAL]}_low_food"

    @property
    def is_on(self) -> bool | None:
        """Return True when the feeder reports that food is low."""
        return None if self._is_on is None else not self._is_on

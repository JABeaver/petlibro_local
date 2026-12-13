"""Maintenance timestamps stored by Home Assistant."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN, MAINTENANCE_KEYS
from .coordinator import PetlibroCoordinator
from .entity import PetlibroBaseEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: PetlibroCoordinator = hass.data[DOMAIN][entry.entry_id]

    async_add_entities(
        PetlibroMaintenanceSensor(coordinator, key) for key in MAINTENANCE_KEYS
    )


class PetlibroMaintenanceSensor(PetlibroBaseEntity, SensorEntity, RestoreEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        return self._coordinator.maintenance[self._attr_translation_key]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        key = self._attr_translation_key
        if self.native_value is None:
            last = await self.async_get_last_state()
            if (
                last
                and last.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)
                and (restored := dt_util.parse_datetime(last.state))
            ):
                self._coordinator.set_maintenance(key, dt_util.as_utc(restored))

        self.async_on_remove(
            self._coordinator.register_maintenance_listener(
                key, self.async_write_ha_state
            )
        )

"""Button platform for Petlibro Local integration."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import (
    CMD_DEVICE_REBOOT,
    CMD_MANUAL_FEEDING,
    DOMAIN,
    MAINTENANCE_LAST_CLEANED,
    MAINTENANCE_LAST_REFILL,
)
from .coordinator import PetlibroCoordinator
from .entity import PetlibroBaseEntity, PetlibroDeviceEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: PetlibroCoordinator = hass.data[DOMAIN][entry.entry_id]

    async_add_entities(
        [
            PetlibroFeedButton(coordinator, "feed_button", "feed"),
            PetlibroRebootButton(coordinator, "reboot_button", "reboot"),
            PetlibroMaintenanceButton(
                coordinator, MAINTENANCE_LAST_CLEANED, "mark_cleaned"
            ),
            PetlibroMaintenanceButton(
                coordinator, MAINTENANCE_LAST_REFILL, "mark_refilled"
            ),
        ]
    )


class PetlibroFeedButton(PetlibroDeviceEntity, ButtonEntity):
    async def async_press(self) -> None:
        await self._coordinator.async_send_command(CMD_MANUAL_FEEDING, grainNum=1)


class PetlibroRebootButton(PetlibroDeviceEntity, ButtonEntity):
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        # A rebooting feeder cannot acknowledge the command.
        await self._coordinator.async_send_command(CMD_DEVICE_REBOOT, expect_ack=False)


class PetlibroMaintenanceButton(PetlibroBaseEntity, ButtonEntity):
    def __init__(
        self, coordinator: PetlibroCoordinator, key: str, translation_key: str
    ) -> None:
        super().__init__(coordinator, f"{key}_button", translation_key)
        self._key = key

    async def async_press(self) -> None:
        self._coordinator.set_maintenance(self._key, dt_util.utcnow())

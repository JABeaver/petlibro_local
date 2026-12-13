"""Switch platform for Petlibro Local integration."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import PetlibroCoordinator
from .entity import PetlibroAttributeEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: PetlibroCoordinator = hass.data[DOMAIN][entry.entry_id]

    async_add_entities(
        [
            PetlibroSwitch(
                coordinator, "hardware_button_lock", "disableHardwareButton"
            ),
            PetlibroSwitch(coordinator, "sound", "soundSwitch", soundAgingType=1),
        ]
    )


class PetlibroSwitch(PetlibroAttributeEntity, SwitchEntity):
    """Feeder configuration switch."""

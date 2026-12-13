"""Light platform for Petlibro Local integration."""

from __future__ import annotations

from typing import ClassVar

from homeassistant.components.light import ColorMode, LightEntity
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
            PetlibroIndicatorLight(
                coordinator, "indicator_lights", "lightSwitch", lightAgingType=1
            )
        ]
    )


class PetlibroIndicatorLight(PetlibroAttributeEntity, LightEntity):
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes: ClassVar[set[ColorMode]] = {ColorMode.ONOFF}

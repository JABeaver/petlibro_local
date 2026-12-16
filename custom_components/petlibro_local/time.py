"""Time platform for Petlibro Local integration: when each meal is fed."""
from __future__ import annotations

from datetime import time as dt_time

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import PetlibroCoordinator
from .entity import PetlibroPlanEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one time entity per meal slot."""
    coordinator: PetlibroCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities(
        PetlibroPlanTime(entry, coordinator, slot)
        for slot in range(1, coordinator.plan_slot_count() + 1)
    )


class PetlibroPlanTime(PetlibroPlanEntity, TimeEntity):
    """Local clock time of one meal."""

    def __init__(
        self, entry: ConfigEntry, coordinator: PetlibroCoordinator, slot: int
    ) -> None:
        """Initialize the time entity."""
        super().__init__(entry, coordinator, slot, "time")

    @property
    def native_value(self) -> dt_time | None:
        """Return the meal time, or None while the slot is empty."""
        plan = self._plan
        if plan is None:
            return None
        hour, minute = (int(part) for part in plan["time"].split(":"))
        return dt_time(hour, minute)

    async def async_set_value(self, value: dt_time) -> None:
        """Set the meal time (seconds are ignored)."""
        await self._async_update_plan(time=f"{value.hour:02d}:{value.minute:02d}")

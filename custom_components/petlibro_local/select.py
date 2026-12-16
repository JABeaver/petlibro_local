"""Select platform for Petlibro Local integration: days each meal is fed."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import PetlibroCoordinator
from .entity import PetlibroPlanEntity
from .feeding_plans import CUSTOM_DAYS, DAY_CHOICES, choice_to_days, days_to_choice
from .helpers import PetlibroCommandError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one days entity per meal slot."""
    coordinator: PetlibroCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities(
        PetlibroPlanDays(entry, coordinator, slot)
        for slot in range(1, coordinator.plan_slot_count() + 1)
    )


class PetlibroPlanDays(PetlibroPlanEntity, SelectEntity):
    """Which days of the week one meal is fed."""

    _attr_options = [*DAY_CHOICES, CUSTOM_DAYS]
    _attr_icon = "mdi:calendar-week"

    def __init__(
        self, entry: ConfigEntry, coordinator: PetlibroCoordinator, slot: int
    ) -> None:
        """Initialize the days entity."""
        super().__init__(entry, coordinator, slot, "days")

    @property
    def current_option(self) -> str | None:
        """Return the matching option, "custom" for any other set of days."""
        plan = self._plan
        return None if plan is None else days_to_choice(plan["days"])

    async def async_select_option(self, option: str) -> None:
        """Set the days. "custom" cannot be chosen, only displayed."""
        days = choice_to_days(option)
        if days is None:
            raise PetlibroCommandError(
                "A custom set of days is set with the petlibro_local."
                "set_feeding_plans action, not from this list"
            )
        await self._async_update_plan(days=days)

"""Number platform for Petlibro Local integration: portions per meal."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_SERIAL,
    DOMAIN,
    MAX_PORTIONS,
    MAX_PORTIONS_DISPENSED,
    MAX_WARN_PORTIONS,
    MIN_WARN_PORTIONS,
)
from .coordinator import PetlibroCoordinator
from .entity import PetlibroBaseEntity, PetlibroPlanEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one portions entity per meal slot."""
    coordinator: PetlibroCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities(
        [
            PetlibroPortionsDispensed(entry, coordinator),
            PetlibroWarnPortions(entry, coordinator),
            *(
                PetlibroPlanPortions(entry, coordinator, slot)
                for slot in range(1, coordinator.plan_slot_count() + 1)
            ),
        ]
    )


class PetlibroPortionsDispensed(PetlibroBaseEntity, NumberEntity):
    """Portions dispensed since the hopper was last refilled.

    Counts every portion the feeder reports as dispensed, scheduled or manual.
    It restarts at 0 when the feeder's low food sensor goes from low back to
    OK, when "Mark refilled" is pressed, or when it is set by hand (to correct it, or to start from a part-full hopper).
    Automations can watch it to warn before the low food sensor trips.
    """

    _attr_translation_key = "portions_dispensed"
    _attr_native_min_value = 0
    _attr_native_max_value = MAX_PORTIONS_DISPENSED
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = "portions"
    _attr_icon = "mdi:counter"

    def __init__(
        self, entry: ConfigEntry, coordinator: PetlibroCoordinator
    ) -> None:
        """Initialize the counter."""
        super().__init__(entry, coordinator)
        self._attr_unique_id = f"{entry.data[CONF_SERIAL]}_portions_since_refill"

    @property
    def native_value(self) -> float:
        """Return the portions dispensed since the last refill."""
        return float(self._coordinator.portions_dispensed)

    async def async_added_to_hass(self) -> None:
        """Follow changes to the count."""
        await super().async_added_to_hass()
        self._unsubscribes.append(
            self._coordinator.register_food_listener(self.async_write_ha_state)
        )

    async def async_set_native_value(self, value: float) -> None:
        """Set the count by hand."""
        self._coordinator.set_portions_dispensed(int(value))


class PetlibroWarnPortions(PetlibroBaseEntity, NumberEntity):
    """Portions since refill at which the food level counts as "getting low".

    The Petlibro Feeder dashboard card turns yellow at this count. It is kept
    in Home Assistant and survives restarts, and automations can read it too.
    """

    _attr_translation_key = "warn_portions"
    _attr_native_min_value = MIN_WARN_PORTIONS
    _attr_native_max_value = MAX_WARN_PORTIONS
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = "portions"
    _attr_icon = "mdi:alert-outline"

    def __init__(
        self, entry: ConfigEntry, coordinator: PetlibroCoordinator
    ) -> None:
        """Initialize the warning threshold."""
        super().__init__(entry, coordinator)
        self._attr_unique_id = f"{entry.data[CONF_SERIAL]}_warn_portions"

    @property
    def native_value(self) -> float:
        """Return the warning threshold."""
        return float(self._coordinator.warn_portions)

    async def async_added_to_hass(self) -> None:
        """Follow changes to the threshold."""
        await super().async_added_to_hass()
        self._unsubscribes.append(
            self._coordinator.register_food_listener(self.async_write_ha_state)
        )

    async def async_set_native_value(self, value: float) -> None:
        """Set the warning threshold."""
        self._coordinator.set_warn_portions(int(value))


class PetlibroPlanPortions(PetlibroPlanEntity, NumberEntity):
    """Number of portions dispensed at one meal."""

    _attr_native_min_value = 1
    _attr_native_max_value = MAX_PORTIONS
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER
    _attr_icon = "mdi:food-drumstick"

    def __init__(
        self, entry: ConfigEntry, coordinator: PetlibroCoordinator, slot: int
    ) -> None:
        """Initialize the portions entity."""
        super().__init__(entry, coordinator, slot, "portions")

    @property
    def native_value(self) -> float | None:
        """Return the portions, or None while the slot is empty."""
        plan = self._plan
        return None if plan is None else float(plan["portions"])

    async def async_set_native_value(self, value: float) -> None:
        """Set the number of portions."""
        await self._async_update_plan(portions=int(value))

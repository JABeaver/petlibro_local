"""Event platform for Petlibro Local integration."""

from __future__ import annotations

from typing import Any, ClassVar

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CMD_GRAIN_OUTPUT, DOMAIN, GRAIN_STEP_END
from .coordinator import PetlibroCoordinator
from .entity import PetlibroDeviceEntity

EVENT_GRAIN_DISPENSED = "grain_dispensed"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: PetlibroCoordinator = hass.data[DOMAIN][entry.entry_id]

    async_add_entities(
        [
            PetlibroGrainOutputEvent(
                coordinator, "grain_output_event", EVENT_GRAIN_DISPENSED
            )
        ]
    )


class PetlibroGrainOutputEvent(PetlibroDeviceEntity, EventEntity):
    """Only GRAIN_END reports the actual amount dispensed."""

    _attr_event_types: ClassVar[list[str]] = [EVENT_GRAIN_DISPENSED]
    _last_grain_num: int | None = None
    _total_dispensed = 0

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.register_event_listener(self._handle_event)
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "last_portions_dispensed": self._last_grain_num,
            "total_dispensed_session": self._total_dispensed,
        }

    @callback
    def _handle_event(self, payload: dict[str, Any]) -> None:
        if payload.get("cmd") != CMD_GRAIN_OUTPUT:
            return
        if payload.get("execStep") != GRAIN_STEP_END:
            return

        actual = payload.get("actualGrainNum", 0)
        expected = payload.get("expectGrainNum")

        self._last_grain_num = actual
        self._total_dispensed += actual

        self._trigger_event(
            EVENT_GRAIN_DISPENSED,
            {
                "portions": actual,
                "expected_portions": expected,
                # A short feed means the hopper jammed or ran empty.
                "short_fed": expected is not None and actual < expected,
                # 1 = scheduled (on-device plan), 2 = manual.
                "feed_type": payload.get("type"),
                "plan_id": payload.get("planId"),
                "timestamp": payload.get("ts"),
                "message_id": payload.get("msgId"),
            },
        )
        self.async_write_ha_state()

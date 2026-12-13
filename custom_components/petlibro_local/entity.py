"""Shared device identity, availability and attribute controls."""

from __future__ import annotations

from typing import Any

from homeassistant.const import CONF_NAME, EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import CMD_ATTR_GET, CMD_ATTR_PUSH, CMD_ATTR_SET, CONF_MODEL, DOMAIN
from .coordinator import PetlibroCoordinator


class PetlibroBaseEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        coordinator: PetlibroCoordinator,
        key: str,
        translation_key: str | None = None,
    ) -> None:
        self._coordinator = coordinator
        self._attr_translation_key = translation_key or key
        self._attr_unique_id = f"{coordinator.serial}_{key}"
        data = coordinator.entry.data
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.serial)},
            name=data.get(CONF_NAME)
            or f"Petlibro {data[CONF_MODEL]} {coordinator.serial}",
            manufacturer="Petlibro",
            model=data[CONF_MODEL],
            serial_number=coordinator.serial,
        )


class PetlibroDeviceEntity(PetlibroBaseEntity):
    @property
    def available(self) -> bool:
        return self._coordinator.available

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.register_availability_listener(self.async_write_ha_state)
        )


class PetlibroAttributeEntity(PetlibroDeviceEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: PetlibroCoordinator, key: str, state_key: str, **fields: Any
    ) -> None:
        super().__init__(coordinator, key)
        self._state_key = state_key
        self._fields = fields
        self._attr_is_on = coordinator.device_state.get(state_key)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.register_event_listener(self._handle_event)
        )

    @callback
    def _handle_event(self, payload: dict[str, Any]) -> None:
        if (
            payload.get("cmd") in (CMD_ATTR_GET, CMD_ATTR_PUSH)
            and self._state_key in payload
        ):
            self._attr_is_on = payload[self._state_key]
            self.async_write_ha_state()

    async def _set_state(self, state: bool) -> None:
        # The app sends filterLedSwitch=True even when switching off.
        await self._coordinator.async_send_command(
            CMD_ATTR_SET,
            filterLedSwitch=True,
            **{self._state_key: state},
            **self._fields,
        )
        self._attr_is_on = state
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_state(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_state(False)

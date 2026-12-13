"""The Petlibro Local integration."""

from __future__ import annotations

import logging

import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import (
    ATTR_CMD,
    ATTR_PAYLOAD,
    ATTR_PORTIONS,
    ATTR_WAIT_FOR_ACK,
    CMD_MANUAL_FEEDING,
    DOMAIN,
    PLATFORMS,
    SERVICE_FEED,
    SERVICE_SEND_COMMAND,
)
from .coordinator import PetlibroCoordinator
from .helpers import PetlibroCommandError

_LOGGER = logging.getLogger(__name__)


def _get_coordinator(hass: HomeAssistant, device_id: str) -> PetlibroCoordinator:
    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        raise PetlibroCommandError(f"Device {device_id} not found")

    serial = next(
        (value for domain, value in device.identifiers if domain == DOMAIN), None
    )
    if serial is None:
        raise PetlibroCommandError(f"Device {device_id} is not a Petlibro Local device")

    for coordinator in hass.data[DOMAIN].values():
        if coordinator.serial == serial:
            return coordinator

    raise PetlibroCommandError(f"Device {serial} is not loaded")


@callback
def _async_remove_stale_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    # Remove obsolete datetime entities from before 0.3.0.
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain not in PLATFORMS:
            registry.async_remove(entity.entity_id)
            _LOGGER.debug("Removed stale entity %s", entity.entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Petlibro Local from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    _async_remove_stale_entities(hass, entry)

    coordinator = PetlibroCoordinator(hass, entry)
    await coordinator.async_setup()
    hass.data[DOMAIN][entry.entry_id] = coordinator

    if not hass.services.has_service(DOMAIN, SERVICE_SEND_COMMAND):
        _register_services(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the entry when its options change."""
    await hass.config_entries.async_reload(entry.entry_id)


def _register_services(hass: HomeAssistant) -> None:
    target = vol.All(cv.ensure_list, [cv.string])
    service_schema = vol.Schema(
        {
            vol.Required("device_id"): target,
            vol.Required(ATTR_CMD): cv.string,
            vol.Optional(ATTR_PAYLOAD, default={}): vol.Any(dict, None),
            vol.Optional(ATTR_WAIT_FOR_ACK, default=True): cv.boolean,
        }
    )

    feed_schema = vol.Schema(
        {
            vol.Required("device_id"): target,
            vol.Required(ATTR_PORTIONS): cv.positive_int,
        }
    )

    async def handle_service(call: ServiceCall) -> None:
        data = call.data
        if not data["device_id"]:
            raise PetlibroCommandError("No device specified")
        # Resolve all targets before sending any command.
        targets = [_get_coordinator(hass, device_id) for device_id in data["device_id"]]
        for coordinator in targets:
            if call.service == SERVICE_FEED:
                await coordinator.async_send_command(
                    CMD_MANUAL_FEEDING, grainNum=data[ATTR_PORTIONS]
                )
            else:
                await coordinator.async_send_command(
                    data[ATTR_CMD],
                    expect_ack=data[ATTR_WAIT_FOR_ACK],
                    **(data[ATTR_PAYLOAD] or {}),
                )

    hass.services.async_register(
        DOMAIN, SERVICE_SEND_COMMAND, handle_service, schema=service_schema
    )
    hass.services.async_register(
        DOMAIN, SERVICE_FEED, handle_service, schema=feed_schema
    )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False

    hass.data[DOMAIN].pop(entry.entry_id).unload()
    if not hass.data[DOMAIN]:
        hass.services.async_remove(DOMAIN, SERVICE_SEND_COMMAND)
        hass.services.async_remove(DOMAIN, SERVICE_FEED)
    return True


async def async_remove_config_entry_device(
    hass: HomeAssistant, config_entry: ConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    return True

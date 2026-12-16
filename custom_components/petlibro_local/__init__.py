"""The Petlibro Local integration."""
from __future__ import annotations

import logging
from pathlib import Path

import voluptuous as vol

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.helpers import device_registry as dr, entity_registry as er
import homeassistant.helpers.config_validation as cv
from homeassistant.loader import async_get_integration

from .const import (
    ATTR_CMD,
    ATTR_PAYLOAD,
    ATTR_PLANS,
    ATTR_PORTIONS,
    ATTR_WAIT_FOR_ACK,
    BLUEPRINT_MARKER,
    CMD_MANUAL_FEEDING,
    CONF_MODEL,
    CONF_SERIAL,
    DOMAIN,
    PLATFORMS,
    SERVICE_FEED,
    SERVICE_GET_FEEDING_PLANS,
    SERVICE_SEND_COMMAND,
    SERVICE_SET_FEEDING_PLANS,
    SERVICE_SYNC_FEEDING_PLANS,
    get_topics,
)
from .coordinator import PetlibroCoordinator
from .feeding_plans import describe_plans, normalize_plans
from .helpers import PetlibroCommandError

_LOGGER = logging.getLogger(__name__)

# The dashboard card shipped with the integration (frontend/petlibro-feeder-card.js).
CARD_URL = f"/{DOMAIN}/petlibro-feeder-card.js"
CARD_FILE = Path(__file__).parent / "frontend" / "petlibro-feeder-card.js"
FRONTEND_REGISTERED = f"{DOMAIN}_frontend_registered"

# Automation blueprints shipped with the integration (blueprints/automation/petlibro_local/).
BLUEPRINT_SOURCE = Path(__file__).parent / "blueprints" / "automation" / DOMAIN
BLUEPRINTS_INSTALLED = f"{DOMAIN}_blueprints_installed"


def _install_blueprints(source: Path, target: Path) -> list[str]:
    """Copy the bundled blueprints into the config folder (runs in the executor).

    A missing blueprint is created. An existing one is replaced only while it
    still carries the managed-by marker, so a copy the user has taken over
    (by deleting the marker line) is never overwritten.

    Returns:
        The file names that were written.
    """
    written: list[str] = []
    if not source.is_dir():
        return written
    target.mkdir(parents=True, exist_ok=True)
    for src in sorted(source.glob("*.yaml")):
        dest = target / src.name
        new_text = src.read_text(encoding="utf-8")
        if dest.exists():
            old_text = dest.read_text(encoding="utf-8")
            if old_text == new_text or BLUEPRINT_MARKER not in old_text:
                continue
        dest.write_text(new_text, encoding="utf-8")
        written.append(src.name)
    return written


async def _async_install_blueprints(hass: HomeAssistant) -> None:
    """Make the integration's automation blueprints available in the UI.

    Home Assistant only reads blueprints from <config>/blueprints, so they are
    copied there. This must never stop the integration from starting, so
    problems are only logged.
    """
    if hass.data.get(BLUEPRINTS_INSTALLED):
        return
    hass.data[BLUEPRINTS_INSTALLED] = True
    target = Path(hass.config.path("blueprints", "automation", DOMAIN))
    try:
        written = await hass.async_add_executor_job(
            _install_blueprints, BLUEPRINT_SOURCE, target
        )
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Could not install the Petlibro blueprints", exc_info=True)
        return
    if written:
        _LOGGER.info("Installed Petlibro blueprints in %s: %s", target, ", ".join(written))


async def _async_register_card(hass: HomeAssistant) -> None:
    """Serve the Petlibro Feeder dashboard card and load it in every dashboard.

    Once loaded, the card appears in the dashboard's "Add card" list. This must
    never stop the integration from starting, so problems are only logged.
    """
    if hass.data.get(FRONTEND_REGISTERED):
        return
    try:
        integration = await async_get_integration(hass, DOMAIN)
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_URL, str(CARD_FILE), cache_headers=False)]
        )
        # The version in the address makes browsers fetch the new file after an update.
        add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")
        hass.data[FRONTEND_REGISTERED] = True
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Could not register the Petlibro Feeder dashboard card", exc_info=True)


def _get_coordinator(hass: HomeAssistant, device_id: str) -> PetlibroCoordinator:
    """Get the coordinator for a device registry ID.

    Args:
        hass: Home Assistant instance.
        device_id: Device registry ID.

    Returns:
        The coordinator handling that device.

    Raises:
        PetlibroCommandError: If the device is unknown or not loaded.
    """
    device_registry = dr.async_get(hass)
    device = device_registry.async_get(device_id)
    if device is None:
        raise PetlibroCommandError(f"Device {device_id} not found")

    serial = next(
        (
            identifier[1]
            for identifier in device.identifiers
            if identifier[0] == DOMAIN
        ),
        None,
    )
    if serial is None:
        raise PetlibroCommandError(
            f"Device {device_id} is not a Petlibro Local device"
        )

    for entry_data in hass.data.get(DOMAIN, {}).values():
        coordinator: PetlibroCoordinator = entry_data["coordinator"]
        if coordinator.entry.data[CONF_SERIAL] == serial:
            return coordinator

    raise PetlibroCommandError(f"Device {serial} is not loaded")


def _target_coordinators(
    hass: HomeAssistant, call: ServiceCall
) -> list[PetlibroCoordinator]:
    """Resolve a service call's device_id target to coordinators."""
    device_ids = call.data.get("device_id", [])
    if isinstance(device_ids, str):
        device_ids = [device_ids]

    if not device_ids:
        raise PetlibroCommandError("No device specified")

    return [_get_coordinator(hass, device_id) for device_id in device_ids]


@callback
def _async_remove_stale_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop registry entries for platforms this integration no longer provides.

    Last cleaned / Last refill were DateTimeEntities in 0.2.0 and are read-only
    timestamp sensors from 0.3.0 on. Without this the old pair lingers in the
    registry as unavailable "restored" entities that nothing will ever write.
    """
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain not in (platform.value for platform in PLATFORMS):
            registry.async_remove(entity.entity_id)
            _LOGGER.debug("Removed stale entity %s", entity.entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Petlibro Local from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    await _async_register_card(hass)
    await _async_install_blueprints(hass)

    _async_remove_stale_entities(hass, entry)

    model = entry.data[CONF_MODEL]
    serial = entry.data[CONF_SERIAL]
    topics = get_topics(model, serial)

    # Create and setup coordinator
    coordinator = PetlibroCoordinator(hass, entry, topics)
    await coordinator.async_setup()

    hass.data[DOMAIN][entry.entry_id] = {
        "config": entry.data,
        "topics": topics,
        "coordinator": coordinator,
    }

    # Register services only once (when first entry is loaded)
    if not hass.services.has_service(DOMAIN, SERVICE_SEND_COMMAND):
        _register_services(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the entry when its options change."""
    await hass.config_entries.async_reload(entry.entry_id)


def _register_services(hass: HomeAssistant) -> None:
    """Register integration services."""

    service_schema = vol.Schema(
        {
            vol.Required("device_id"): vol.Any(cv.string, [cv.string]),
            vol.Required(ATTR_CMD): cv.string,
            vol.Optional(ATTR_PAYLOAD, default={}): vol.Any(dict, None),
            vol.Optional(ATTR_WAIT_FOR_ACK, default=True): cv.boolean,
        }
    )

    feed_schema = vol.Schema(
        {
            vol.Required("device_id"): vol.Any(cv.string, [cv.string]),
            vol.Required(ATTR_PORTIONS): cv.positive_int,
        }
    )

    set_plans_schema = vol.Schema(
        {
            vol.Required("device_id"): vol.Any(cv.string, [cv.string]),
            vol.Required(ATTR_PLANS): normalize_plans,
            vol.Optional(ATTR_WAIT_FOR_ACK, default=True): cv.boolean,
        }
    )

    device_only_schema = vol.Schema(
        {vol.Required("device_id"): vol.Any(cv.string, [cv.string])}
    )

    async def async_send_command(call: ServiceCall) -> None:
        """Handle the send_command service call."""
        cmd = call.data[ATTR_CMD]
        payload_data = call.data.get(ATTR_PAYLOAD, {}) or {}
        wait_for_ack = call.data[ATTR_WAIT_FOR_ACK]

        for coordinator in _target_coordinators(hass, call):
            await coordinator.async_send_command(
                cmd, expect_ack=wait_for_ack, **payload_data
            )

            _LOGGER.debug(
                "Sent command %s to device %s",
                cmd,
                coordinator.entry.data[CONF_SERIAL],
            )

    async def async_feed(call: ServiceCall) -> None:
        """Handle the feed service call."""
        portions = call.data[ATTR_PORTIONS]

        for coordinator in _target_coordinators(hass, call):
            await coordinator.async_send_command(
                CMD_MANUAL_FEEDING, grainNum=portions
            )

            _LOGGER.debug(
                "Manual feeding: %d portion(s) to device %s",
                portions,
                coordinator.entry.data[CONF_SERIAL],
            )

    async def async_set_feeding_plans(call: ServiceCall) -> None:
        """Replace the feeding schedule and send it to the feeder."""
        plans = call.data[ATTR_PLANS]
        wait_for_ack = call.data[ATTR_WAIT_FOR_ACK]

        for coordinator in _target_coordinators(hass, call):
            await coordinator.async_set_feeding_plans(
                plans, expect_ack=wait_for_ack
            )

            _LOGGER.debug(
                "Set %d feeding plan(s) on device %s",
                len(plans),
                coordinator.entry.data[CONF_SERIAL],
            )

    async def async_sync_feeding_plans(call: ServiceCall) -> None:
        """Send the stored feeding schedule to the feeder again."""
        for coordinator in _target_coordinators(hass, call):
            await coordinator.async_push_feeding_plans()

    async def async_get_feeding_plans(call: ServiceCall) -> ServiceResponse:
        """Return the stored schedule and what the feeder is sent for it."""
        response: dict[str, object] = {}
        for coordinator in _target_coordinators(hass, call):
            managed = coordinator.feeding_schedule_managed
            response[coordinator.entry.data[CONF_SERIAL]] = {
                "managed": managed,
                "plans": describe_plans(coordinator.feeding_schedule),
                "sent_to_device": (
                    coordinator.current_device_plans() if managed else []
                ),
            }
        return response

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_FEEDING_PLANS,
        async_set_feeding_plans,
        schema=set_plans_schema,
        supports_response=SupportsResponse.NONE,
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SYNC_FEEDING_PLANS,
        async_sync_feeding_plans,
        schema=device_only_schema,
        supports_response=SupportsResponse.NONE,
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_FEEDING_PLANS,
        async_get_feeding_plans,
        schema=device_only_schema,
        supports_response=SupportsResponse.ONLY,
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_COMMAND,
        async_send_command,
        schema=service_schema,
        supports_response=False,
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_FEED,
        async_feed,
        schema=feed_schema,
        supports_response=False,
    )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        # Unload coordinator
        coordinator: PetlibroCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
        await coordinator.async_unload()

        hass.data[DOMAIN].pop(entry.entry_id)

        # Only remove services if no more entries exist
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, SERVICE_SEND_COMMAND)
            hass.services.async_remove(DOMAIN, SERVICE_FEED)
            hass.services.async_remove(DOMAIN, SERVICE_SET_FEEDING_PLANS)
            hass.services.async_remove(DOMAIN, SERVICE_GET_FEEDING_PLANS)
            hass.services.async_remove(DOMAIN, SERVICE_SYNC_FEEDING_PLANS)

    return unload_ok


async def async_remove_config_entry_device(
    hass: HomeAssistant, config_entry: ConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Remove a config entry from a device.

    Since each config entry represents a single device, removing the device
    means removing the entire config entry.
    """
    return True

"""Helper functions for the Petlibro Local integration."""

from __future__ import annotations

import json
import logging
from typing import Any

from homeassistant.components import mqtt
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)


class PetlibroCommandError(HomeAssistantError):
    """Error when sending a command to the Petlibro device."""


async def publish_payload(
    hass: HomeAssistant,
    topic: str,
    payload: dict[str, Any],
) -> None:
    try:
        await mqtt.async_publish(hass, topic, json.dumps(payload), qos=0, retain=False)
    except Exception as err:
        _LOGGER.error("Failed to publish %s to %s: %s", payload.get("cmd"), topic, err)
        raise PetlibroCommandError(
            f"Failed to send {payload.get('cmd')} to device: {err}"
        ) from err

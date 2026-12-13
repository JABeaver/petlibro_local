"""Coordinator for the Petlibro Local integration."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .const import (
    AVAILABILITY_TIMEOUT,
    CMD_ATTR_GET,
    CMD_DEVICE_START,
    CMD_GET_FEEDING_PLAN,
    CMD_HEARTBEAT,
    CMD_NTP,
    COMMAND_ACK_TIMEOUT,
    CONF_FEEDING_PLAN_REPLY,
    CONF_MODEL,
    CONF_SERIAL,
    DOMAIN,
    FEEDING_PLAN_REPLY_EMPTY,
    MAINTENANCE_KEYS,
    SEEN_EVENT_CACHE_SIZE,
    get_topics,
)
from .helpers import PetlibroCommandError, publish_payload

_LOGGER = logging.getLogger(__name__)


class PetlibroCoordinator:
    """Share one set of MQTT subscriptions per feeder."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.serial = entry.data[CONF_SERIAL]
        self.topics = get_topics(entry.data[CONF_MODEL], self.serial)

        self._event_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._availability_listeners: list[Callable[[], None]] = []
        self._maintenance_listeners: dict[str, list[Callable[[], None]]] = {
            key: [] for key in MAINTENANCE_KEYS
        }
        self._unsubscribes: list[Callable[[], None]] = []
        self.device_state: dict[str, Any] = {}
        self.maintenance: dict[str, datetime | None] = dict.fromkeys(MAINTENANCE_KEYS)

        # msgId -> future resolved by the device's ack on device/service/post
        self._pending_acks: dict[str, asyncio.Future[dict[str, Any]]] = {}

        # (cmd, msgId, execStep) tuples already dispatched, so a retransmission
        # is acked again but not counted twice.
        self._seen_events: deque[tuple[str, str, str | None]] = deque(
            maxlen=SEEN_EVENT_CACHE_SIZE
        )

        self.available = False
        self._cancel_availability: Callable[[], None] | None = None

    def register_event_listener(
        self, listener: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        self._event_listeners.append(listener)
        return partial(self._event_listeners.remove, listener)

    def register_availability_listener(
        self, listener: Callable[[], None]
    ) -> Callable[[], None]:
        self._availability_listeners.append(listener)
        return partial(self._availability_listeners.remove, listener)

    def register_maintenance_listener(
        self, key: str, listener: Callable[[], None]
    ) -> Callable[[], None]:
        self._maintenance_listeners[key].append(listener)
        return partial(self._maintenance_listeners[key].remove, listener)

    @callback
    def set_maintenance(self, key: str, value: datetime | None) -> None:
        self.maintenance[key] = value
        for listener in list(self._maintenance_listeners[key]):
            listener()
        _LOGGER.debug("Maintenance timestamp %s set to %s", key, value)

    async def async_setup(self) -> None:
        for topic_key, handler in (
            ("event", self._event_received),
            ("heartbeat", self._heartbeat_received),
            ("ntp", self._ntp_received),
            ("service_ack", self._service_ack_received),
        ):
            self._unsubscribes.append(
                await mqtt.async_subscribe(
                    self.hass, self.topics[topic_key], handler, qos=0
                )
            )

        # Seed state. If the device is offline this goes nowhere; the first
        # message from it flips availability and re-requests.
        await self.async_request_state()

    @callback
    def unload(self) -> None:
        for unsubscribe in self._unsubscribes:
            unsubscribe()
        self._unsubscribes.clear()

        if self._cancel_availability:
            self._cancel_availability()
            self._cancel_availability = None

        for future in self._pending_acks.values():
            if not future.done():
                future.cancel()
        self._pending_acks.clear()

    @callback
    def _event_received(self, msg: mqtt.ReceiveMessage) -> None:
        # Ack retries before deduplication. Acking ATTR_GET_SERVICE would
        # start a loop because the feeder treats that ack as a new request.
        payload = self._parse(msg)
        if payload is None:
            return

        self._note_message()

        cmd = payload.get("cmd")
        msg_id = payload.get("msgId")
        if cmd and msg_id and cmd != CMD_ATTR_GET:
            self.hass.async_create_task(self._async_ack_event(cmd, payload))

        key = (cmd or "", msg_id or "", payload.get("execStep"))
        if msg_id and key in self._seen_events:
            _LOGGER.debug("Duplicate %s (msgId %s)", cmd, msg_id)
            return
        if msg_id:
            self._seen_events.append(key)

        self.device_state.update(payload)

        if cmd == CMD_DEVICE_START:
            self._handle_device_start(payload)

        for listener in list(self._event_listeners):
            listener(payload)

    @callback
    def _heartbeat_received(self, msg: mqtt.ReceiveMessage) -> None:
        payload = self._parse(msg)
        if payload is None or payload.get("cmd") != CMD_HEARTBEAT:
            return

        self._note_message()

    @callback
    def _ntp_received(self, msg: mqtt.ReceiveMessage) -> None:
        payload = self._parse(msg)
        if payload is None or payload.get("cmd") != CMD_NTP:
            return

        self._note_message()
        self.hass.async_create_task(self._async_reply_ntp())

    @callback
    def _service_ack_received(self, msg: mqtt.ReceiveMessage) -> None:
        payload = self._parse(msg)
        if payload is None:
            return

        self._note_message()

        msg_id = payload.get("msgId")
        future = self._pending_acks.get(msg_id) if msg_id else None
        if future is not None and not future.done():
            future.set_result(payload)
        else:
            _LOGGER.debug(
                "Unmatched ack for %s (msgId %s, code %s)",
                payload.get("cmd"),
                msg_id,
                payload.get("code"),
            )

    @callback
    def _parse(self, msg: mqtt.ReceiveMessage) -> dict[str, Any] | None:
        try:
            payload = json.loads(msg.payload)
        except (TypeError, ValueError):
            _LOGGER.warning("Invalid JSON on %s: %s", msg.topic, msg.payload)
            return None

        if not isinstance(payload, dict):
            _LOGGER.warning("Unexpected payload on %s: %s", msg.topic, payload)
            return None

        return payload

    @callback
    def _handle_device_start(self, payload: dict[str, Any]) -> None:
        self.hass.async_create_task(self.async_request_state())

        updates: dict[str, Any] = {}
        if software_version := payload.get("softwareVersion"):
            updates["sw_version"] = software_version
        if hardware_version := payload.get("hardwareVersion"):
            updates["hw_version"] = hardware_version
        if mac := payload.get("mac"):
            updates["merge_connections"] = {
                (dr.CONNECTION_NETWORK_MAC, dr.format_mac(mac))
            }
        if not updates:
            return

        device_registry = dr.async_get(self.hass)
        device = device_registry.async_get_device(identifiers={(DOMAIN, self.serial)})
        if device is not None:
            device_registry.async_update_device(device.id, **updates)

    async def _async_ack_event(self, cmd: str, payload: dict[str, Any]) -> None:
        ack: dict[str, Any] = {
            "cmd": cmd,
            "ts": int(time.time() * 1000),
            "msgId": payload["msgId"],
            "code": 0,
        }

        if exec_step := payload.get("execStep"):
            ack["execStep"] = exec_step

        # Sending an empty plan explicitly erases the on-device schedule.
        if (
            cmd == CMD_GET_FEEDING_PLAN
            and self.entry.options.get(CONF_FEEDING_PLAN_REPLY)
            == FEEDING_PLAN_REPLY_EMPTY
        ):
            ack["plans"] = []

        try:
            await publish_payload(self.hass, self.topics["event_ack"], ack)
        except PetlibroCommandError as err:
            _LOGGER.warning("Could not ack %s: %s", cmd, err)
            return

        _LOGGER.debug("Acked %s (msgId %s)", cmd, payload["msgId"])

    async def _async_reply_ntp(self) -> None:
        offset = dt_util.now().utcoffset() or timedelta(0)
        reply = {
            "cmd": CMD_NTP,
            "ts": int(time.time() * 1000),
            "code": 0,
            "calibrationTag": True,
            "timezone": int(offset.total_seconds() // 3600),
        }

        try:
            await publish_payload(self.hass, self.topics["ntp_reply"], reply)
        except PetlibroCommandError as err:
            _LOGGER.warning("Could not answer NTP request: %s", err)
            return

        _LOGGER.debug("Answered NTP request with %s", reply)

    async def async_request_state(self) -> None:
        try:
            await self.async_send_command(CMD_ATTR_GET, expect_ack=False)
        except PetlibroCommandError as err:
            _LOGGER.debug("Could not request device state: %s", err)
            return

        _LOGGER.debug("Requested device state")

    async def async_send_command(
        self,
        cmd: str,
        expect_ack: bool = True,
        **payload: Any,
    ) -> dict[str, Any] | None:
        msg_id = uuid.uuid4().hex
        payload = {
            "cmd": cmd,
            **payload,
            "ts": int(time.time() * 1000),
            "msgId": msg_id,
        }
        future = self.hass.loop.create_future() if expect_ack else None
        if future is not None:
            self._pending_acks[msg_id] = future
        try:
            await publish_payload(self.hass, self.topics["command"], payload)
            if future is None:
                return None
            try:
                async with asyncio.timeout(COMMAND_ACK_TIMEOUT):
                    ack = await future
            except TimeoutError as err:
                raise PetlibroCommandError(
                    f"Device did not acknowledge {cmd} within "
                    f"{COMMAND_ACK_TIMEOUT}s -- it is most likely offline or "
                    f"not connected to this broker"
                ) from err
        finally:
            self._pending_acks.pop(msg_id, None)

        code = ack.get("code")
        if code not in (0, None):
            raise PetlibroCommandError(f"Device rejected {cmd} with code {code}")

        return ack

    @callback
    def _note_message(self) -> None:
        if self._cancel_availability:
            self._cancel_availability()

        self._cancel_availability = async_call_later(
            self.hass, AVAILABILITY_TIMEOUT, self._availability_timeout
        )

        if self.available:
            return

        self.available = True
        _LOGGER.debug("Device %s is online", self.serial)
        self._notify_availability()

        # We may have missed the boot-time state push while it was away.
        self.hass.async_create_task(self.async_request_state())

    @callback
    def _availability_timeout(self, _now: Any) -> None:
        self._cancel_availability = None
        if not self.available:
            return

        self.available = False
        _LOGGER.debug(
            "No message from %s %s in %ss, marking unavailable",
            self.entry.data[CONF_MODEL],
            self.serial,
            AVAILABILITY_TIMEOUT,
        )
        self._notify_availability()

    @callback
    def _notify_availability(self) -> None:
        for listener in list(self._availability_listeners):
            listener()

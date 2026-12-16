"""Coordinator for the Petlibro Local integration."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_call_later, async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    AVAILABILITY_TIMEOUT,
    CMD_ATTR_GET,
    ATTR_SURPLUS_GRAIN,
    CMD_FEEDING_PLAN,
    CMD_GRAIN_OUTPUT,
    GRAIN_STEP_END,
    MAINTENANCE_LAST_REFILL,
    DEFAULT_WARN_PORTIONS,
    MAX_PORTIONS_DISPENSED,
    MAX_WARN_PORTIONS,
    MIN_WARN_PORTIONS,
    CONF_PLAN_SLOTS,
    DEFAULT_PLAN_SLOTS,
    MAX_FEEDING_PLANS,
    PLAN_EDIT_DEBOUNCE,
    CMD_DEVICE_START,
    CMD_GET_FEEDING_PLAN,
    CMD_HEARTBEAT,
    CMD_NTP,
    COMMAND_ACK_TIMEOUT,
    CONF_FEEDING_PLAN_REPLY,
    CONF_MODEL,
    CONF_SERIAL,
    DEFAULT_FEEDING_PLAN_REPLY,
    DOMAIN,
    DST_RESYNC_DELAY,
    FEEDING_PLAN_REPLY_EMPTY,
    MAINTENANCE_KEYS,
    PLAN_PUSH_COOLDOWN,
    SEEN_EVENT_CACHE_SIZE,
    STORAGE_VERSION,
)
from .feeding_plans import (
    NEW_PLAN_DEFAULTS,
    describe_plans,
    normalize_plan,
    normalize_plans,
    to_device_plans,
)
from .helpers import PetlibroCommandError, new_msg_id, publish_command, publish_payload

_LOGGER = logging.getLogger(__name__)



def _dst_transitions(tz: Any, now_ts: float, count: int = 2) -> list[tuple[int, int]]:
    """Return the next UTC-offset changes for tz as (new_offset_seconds, utc_ms).

    Looks ahead up to three years, a day at a time, then bisects each change
    down to the exact second.
    """

    def offset_at(ts: int) -> int:
        return int(datetime.fromtimestamp(ts, tz).utcoffset().total_seconds())

    found: list[tuple[int, int]] = []
    start = int(now_ts)
    current = offset_at(start)
    end = start + 3 * 366 * 86400
    while start < end and len(found) < count:
        probe = start + 86400
        new_offset = offset_at(probe)
        if new_offset != current:
            lo, hi = start, probe
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if offset_at(mid) == current:
                    lo = mid
                else:
                    hi = mid
            found.append((new_offset, hi * 1000))
            current = new_offset
        start = probe
    return found


class PetlibroCoordinator:
    """Coordinator for managing shared MQTT subscriptions.

    Subscribes to the device's four outbound topics once and dispatches parsed
    messages to registered listeners, avoiding duplicate subscriptions and
    redundant JSON parsing.

    It also holds the broker side of the protocol the device expects an answer
    to. The device publishes at QoS 1 and retries every event until something
    acks it on ``device/event/sub``, and it asks for the time on
    ``device/ntp/post`` until it gets a reply on ``device/ntp/sub``. Without
    those answers the feeder republishes forever.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        topics: dict[str, str],
    ) -> None:
        """Initialize the coordinator.

        Args:
            hass: Home Assistant instance.
            entry: Config entry for this device.
            topics: Dictionary of MQTT topics.
        """
        self.hass = hass
        self.entry = entry
        self.topics = topics

        self._event_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._heartbeat_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._availability_listeners: list[Callable[[bool], None]] = []
        self._maintenance_listeners: dict[
            str, list[Callable[[datetime | None], None]]
        ] = {key: [] for key in MAINTENANCE_KEYS}

        self._unsubscribes: list[Callable[[], None]] = []
        self._device_state: dict[str, Any] = {}
        self._maintenance: dict[str, datetime | None] = dict.fromkeys(
            MAINTENANCE_KEYS
        )

        # msgId -> future resolved by the device's ack on device/service/post
        self._pending_acks: dict[str, asyncio.Future[dict[str, Any]]] = {}

        # (cmd, msgId, execStep) tuples already dispatched, so a retransmission
        # is acked again but not counted twice.
        self._seen_events: deque[tuple[str, str, str | None]] = deque(
            maxlen=SEEN_EVENT_CACHE_SIZE
        )

        self._available = False
        self._cancel_availability: Callable[[], None] | None = None

        # The feeding schedule Home Assistant manages, in local time. None
        # means "never set from Home Assistant": the feeder's own schedule is
        # left alone. See the feeding plan section below.
        self._plan_store: Store = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.feeding_plans.{entry.entry_id}"
        )
        self._feeding_schedule: dict[str, Any] | None = None
        self._cancel_dst_resync: Callable[[], None] | None = None
        self._cancel_plan_push: Callable[[], None] | None = None

        # Food tracking: portions dispensed since the hopper was last refilled,
        # and the last low food reading, kept across restarts so a refill that
        # happened while Home Assistant was down is still noticed.
        self._food_store: Store = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.food.{entry.entry_id}"
        )
        self._portions_dispensed = 0
        self._warn_portions = DEFAULT_WARN_PORTIONS
        self._last_surplus: bool | None = None
        self._food_listeners: list[Callable[[], None]] = []
        self._plan_listeners: list[Callable[[], None]] = []
        self._last_plan_push = 0.0

    @property
    def device_state(self) -> dict[str, Any]:
        """Return the merged device state built from ATTR_PUSH_EVENT pushes."""
        return self._device_state

    @property
    def available(self) -> bool:
        """Return True while the device is heartbeating."""
        return self._available

    @property
    def _feeding_plan_reply(self) -> str:
        """Return how GET_FEEDING_PLAN_EVENT should be answered."""
        return self.entry.options.get(
            CONF_FEEDING_PLAN_REPLY, DEFAULT_FEEDING_PLAN_REPLY
        )

    # ------------------------------------------------------------------
    # Listener registration
    # ------------------------------------------------------------------

    def register_event_listener(
        self, listener: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        """Register a listener for event messages.

        Args:
            listener: Callback function that receives parsed payload.

        Returns:
            Unsubscribe function.
        """
        return self._register(self._event_listeners, listener)

    def register_heartbeat_listener(
        self, listener: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        """Register a listener for heartbeat messages.

        Args:
            listener: Callback function that receives parsed payload.

        Returns:
            Unsubscribe function.
        """
        return self._register(self._heartbeat_listeners, listener)

    def register_availability_listener(
        self, listener: Callable[[bool], None]
    ) -> Callable[[], None]:
        """Register a listener notified when the device appears or goes quiet.

        Args:
            listener: Callback function that receives the new availability.

        Returns:
            Unsubscribe function.
        """
        return self._register(self._availability_listeners, listener)

    def register_maintenance_listener(
        self, key: str, listener: Callable[[datetime | None], None]
    ) -> Callable[[], None]:
        """Register a listener for one maintenance timestamp.

        Args:
            key: One of the MAINTENANCE_KEYS.
            listener: Callback function that receives the new value.

        Returns:
            Unsubscribe function.
        """
        return self._register(self._maintenance_listeners[key], listener)

    @staticmethod
    def _register(
        listeners: list[Callable[..., None]], listener: Callable[..., None]
    ) -> Callable[[], None]:
        """Append a listener and return its unsubscribe callback."""
        listeners.append(listener)

        def unsubscribe() -> None:
            if listener in listeners:
                listeners.remove(listener)

        return unsubscribe

    # ------------------------------------------------------------------
    # Maintenance timestamps (Home Assistant side bookkeeping)
    # ------------------------------------------------------------------

    def get_maintenance(self, key: str) -> datetime | None:
        """Return a maintenance timestamp, or None if never recorded."""
        return self._maintenance[key]

    @callback
    def set_maintenance(
        self, key: str, value: datetime | None, *, restored: bool = False
    ) -> None:
        """Set a maintenance timestamp and notify its entity.

        Args:
            key: One of the MAINTENANCE_KEYS.
            value: The new timestamp, or None to clear it.
            restored: True when the value is only being read back from the
                previous Home Assistant run. That is not a new refill, so it
                must not reset the portion count.
        """
        self._maintenance[key] = value
        for listener in list(self._maintenance_listeners[key]):
            listener(value)
        if key == MAINTENANCE_LAST_REFILL and value is not None and not restored:
            self.reset_portions_dispensed("marked refilled")
        _LOGGER.debug("Maintenance timestamp %s set to %s", key, value)

    # ------------------------------------------------------------------
    # Setup / teardown
    # ------------------------------------------------------------------

    async def async_setup(self) -> None:
        """Load the stored schedule and subscribe to the device's topics."""
        await self._async_load_feeding_schedule()
        await self._async_load_food()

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

        self._schedule_dst_resync()

        # Seed state. If the device is offline this goes nowhere; the first
        # message from it flips availability and re-requests.
        await self.async_request_state()

    async def async_unload(self) -> None:
        """Unsubscribe from MQTT topics and cancel timers."""
        # A delayed save may still be pending (a reload right after a feed).
        await self._food_store.async_save(self._food_data())

        for unsubscribe in self._unsubscribes:
            unsubscribe()
        self._unsubscribes.clear()

        if self._cancel_availability:
            self._cancel_availability()
            self._cancel_availability = None

        if self._cancel_dst_resync:
            self._cancel_dst_resync()
            self._cancel_dst_resync = None

        if self._cancel_plan_push:
            self._cancel_plan_push()
            self._cancel_plan_push = None

        for future in self._pending_acks.values():
            if not future.done():
                future.cancel()
        self._pending_acks.clear()

    # ------------------------------------------------------------------
    # Inbound message handlers
    # ------------------------------------------------------------------

    @callback
    def _event_received(self, msg: mqtt.ReceiveMessage) -> None:
        """Handle a message on device/event/post.

        Every event carrying a msgId is acked on device/event/sub, including
        retransmissions of events we have already seen -- the device retried
        precisely because it did not get the first ack. Only the first copy is
        dispatched to entities.
        """
        payload = self._parse(msg)
        if payload is None:
            return

        self._note_message()

        cmd = payload.get("cmd")
        msg_id = payload.get("msgId")
        if cmd and msg_id and cmd.endswith("_EVENT"):
            self.hass.async_create_task(self._async_ack_event(cmd, payload))

        key = (cmd or "", msg_id or "", payload.get("execStep"))
        if msg_id and key in self._seen_events:
            _LOGGER.debug("Re-acked duplicate %s (msgId %s)", cmd, msg_id)
            return
        if msg_id:
            self._seen_events.append(key)

        # Before the cache is overwritten, so the previous low food reading is
        # still there to compare against.
        self._track_food(payload)

        self._device_state.update(payload)

        if cmd == CMD_DEVICE_START:
            self._handle_device_start(payload)

        for listener in list(self._event_listeners):
            listener(payload)

    @callback
    def _heartbeat_received(self, msg: mqtt.ReceiveMessage) -> None:
        """Handle a message on device/heart/post. Heartbeats are not acked."""
        payload = self._parse(msg)
        if payload is None or payload.get("cmd") != CMD_HEARTBEAT:
            return

        self._note_message()

        for listener in list(self._heartbeat_listeners):
            listener(payload)

    @callback
    def _ntp_received(self, msg: mqtt.ReceiveMessage) -> None:
        """Handle a message on device/ntp/post.

        The device asks for the time on boot and keeps asking until answered,
        so reply with the same shape the vendor's broker did.
        """
        payload = self._parse(msg)
        if payload is None or payload.get("cmd") != CMD_NTP:
            return

        self._note_message()
        self.hass.async_create_task(self._async_reply_ntp())

    @callback
    def _service_ack_received(self, msg: mqtt.ReceiveMessage) -> None:
        """Handle a message on device/service/post.

        These are the device's acks for commands we sent. Resolving the pending
        future here is what lets a command report success or failure instead of
        silently doing nothing.
        """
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
        """Parse a JSON MQTT payload, or None if it is not a JSON object."""
        try:
            payload = json.loads(msg.payload)
        except (json.JSONDecodeError, TypeError, ValueError):
            _LOGGER.warning(
                "Invalid JSON on %s: %s", msg.topic, msg.payload
            )
            return None

        if not isinstance(payload, dict):
            _LOGGER.warning("Unexpected payload on %s: %s", msg.topic, payload)
            return None

        return payload

    @callback
    def _handle_device_start(self, payload: dict[str, Any]) -> None:
        """Record firmware metadata and re-seed state after a device reboot."""
        self.hass.async_create_task(self.async_request_state())
        # The vendor cloud pushes the schedule right after a boot; do the same.
        self.hass.async_create_task(self._async_push_quietly("device start"))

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
        device = device_registry.async_get_device(
            identifiers={(DOMAIN, self.entry.data[CONF_SERIAL])}
        )
        if device is not None:
            device_registry.async_update_device(device.id, **updates)

    # ------------------------------------------------------------------
    # Outbound protocol answers
    # ------------------------------------------------------------------

    async def _async_ack_event(self, cmd: str, payload: dict[str, Any]) -> None:
        """Ack one device event on device/event/sub.

        Mirrors the vendor broker: the command name, the event's own msgId and
        ``code: 0``, plus ``execStep`` echoed back for GRAIN_OUTPUT_EVENT.
        """
        ack: dict[str, Any] = {
            "cmd": cmd,
            "ts": int(time.time() * 1000),
            "msgId": payload["msgId"],
            "code": 0,
        }

        if exec_step := payload.get("execStep"):
            ack["execStep"] = exec_step

        if cmd == CMD_GET_FEEDING_PLAN:
            # The device is asking what its schedule should be. Answering with
            # a plan list is authoritative. Once a schedule has been set from
            # Home Assistant it is the answer, exactly as the vendor cloud
            # answers with the schedule from the app. Until then the device
            # keeps whatever it has, unless the option below says to wipe it,
            # which is only correct if Home Assistant owns all feeding.
            if self._feeding_schedule is not None:
                ack["plans"] = self.current_device_plans()
            elif self._feeding_plan_reply == FEEDING_PLAN_REPLY_EMPTY:
                ack["plans"] = []

        try:
            await publish_payload(self.hass, self.topics["event_ack"], ack)
        except PetlibroCommandError as err:
            _LOGGER.warning("Could not ack %s: %s", cmd, err)
            return

        _LOGGER.debug("Acked %s (msgId %s)", cmd, payload["msgId"])

    async def _async_reply_ntp(self) -> None:
        """Answer the device's NTP request on device/ntp/sub."""
        local_now = dt_util.now()
        offset = local_now.utcoffset() or timedelta(0)
        reply = {
            "cmd": CMD_NTP,
            "ts": int(time.time() * 1000),
            "code": 0,
            "calibrationTag": True,
            "timezoneOffsetSeconds": int(offset.total_seconds()),
            "timezone": int(offset.total_seconds() // 3600),
        }
        # The vendor cloud also tells the device about the next two DST
        # changes, so mirror that.
        transitions = _dst_transitions(local_now.tzinfo, time.time())
        for name, item in zip(("next", "secondNext"), transitions):
            new_offset, utc_ms = item
            reply[f"{name}DSTOffsetSeconds"] = new_offset
            reply[f"{name}DSTTransitionTs"] = utc_ms

        try:
            await publish_payload(self.hass, self.topics["ntp_reply"], reply)
        except PetlibroCommandError as err:
            _LOGGER.warning("Could not answer NTP request: %s", err)
            return

        _LOGGER.debug("Answered NTP request with %s", reply)

    async def async_request_state(self) -> None:
        """Ask the device for its full attribute state."""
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
        """Send a command and, by default, wait for the device to ack it.

        Args:
            cmd: Command name.
            expect_ack: Wait for the ack on device/service/post. Set False for
                commands the device cannot answer, such as DEVICE_REBOOT.
            **payload: Additional payload fields.

        Returns:
            The device's ack payload, or None when not waiting for one.

        Raises:
            PetlibroCommandError: If the publish fails, the device does not ack
                within COMMAND_ACK_TIMEOUT, or it acks with a non-zero code.
        """
        msg_id = new_msg_id()

        if not expect_ack:
            await publish_command(
                self.hass, self.topics["command"], cmd, msg_id=msg_id, **payload
            )
            return None

        future: asyncio.Future[dict[str, Any]] = self.hass.loop.create_future()
        self._pending_acks[msg_id] = future
        try:
            await publish_command(
                self.hass, self.topics["command"], cmd, msg_id=msg_id, **payload
            )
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
            raise PetlibroCommandError(
                f"Device rejected {cmd} with code {code}"
            )

        return ack

    # ------------------------------------------------------------------
    # Food level
    # ------------------------------------------------------------------
    #
    # Two separate things. The feeder's own low food sensor (surplusGrain) is
    # passed through as it is. On top of that we count the portions dispensed
    # since the last refill, which lets Home Assistant warn well before the
    # sensor trips. The count restarts when the sensor goes from low back to
    # OK (a refill), when "Mark refilled" is pressed, or when it is set by hand.
    # The count is saved to storage and survives Home Assistant restarts.

    @property
    def portions_dispensed(self) -> int:
        """Return the portions dispensed since the last refill."""
        return self._portions_dispensed

    @property
    def warn_portions(self) -> int:
        """Return the portion count at which the dashboard card turns yellow."""
        return self._warn_portions

    def register_food_listener(
        self, listener: Callable[[], None]
    ) -> Callable[[], None]:
        """Register a listener called when the portion count changes."""
        return self._register(self._food_listeners, listener)

    async def _async_load_food(self) -> None:
        """Load the stored portion count and last low food reading."""
        data = await self._food_store.async_load()
        if not isinstance(data, dict):
            return
        portions = data.get("portions")
        if isinstance(portions, int) and not isinstance(portions, bool) and portions >= 0:
            self._portions_dispensed = portions
        warn = data.get("warn_portions")
        if (
            isinstance(warn, int)
            and not isinstance(warn, bool)
            and MIN_WARN_PORTIONS <= warn <= MAX_WARN_PORTIONS
        ):
            self._warn_portions = warn
        surplus = data.get("surplus")
        if isinstance(surplus, bool):
            self._last_surplus = surplus

    def _food_data(self) -> dict[str, Any]:
        return {
            "portions": self._portions_dispensed,
            "warn_portions": self._warn_portions,
            "surplus": self._last_surplus,
        }

    @callback
    def _food_changed(self) -> None:
        """Save the food data soon and tell the entities."""
        self._food_store.async_delay_save(self._food_data, 1)
        for listener in list(self._food_listeners):
            listener()

    @callback
    def _track_food(self, payload: dict[str, Any]) -> None:
        """Count dispensed portions and watch the low food sensor."""
        changed = False

        if (
            payload.get("cmd") == CMD_GRAIN_OUTPUT
            and payload.get("execStep") == GRAIN_STEP_END
        ):
            actual = payload.get("actualGrainNum")
            if isinstance(actual, int) and not isinstance(actual, bool) and actual > 0:
                self._portions_dispensed += actual
                changed = True

        surplus = payload.get(ATTR_SURPLUS_GRAIN)
        if isinstance(surplus, bool):
            if self._last_surplus is False and surplus is True:
                # Low food went back to OK: the hopper has been refilled.
                _LOGGER.info(
                    "Low food cleared; resetting portions dispensed from %s to 0",
                    self._portions_dispensed,
                )
                self._portions_dispensed = 0
                changed = True
            if surplus != self._last_surplus:
                self._last_surplus = surplus
                changed = True

        if changed:
            self._food_changed()

    @callback
    def reset_portions_dispensed(self, reason: str = "reset") -> None:
        """Set the portion count back to zero."""
        _LOGGER.debug("Portions dispensed reset (%s)", reason)
        self._portions_dispensed = 0
        self._food_changed()

    @callback
    def set_portions_dispensed(self, value: int) -> None:
        """Set the portion count by hand, for example to correct it."""
        if not 0 <= value <= MAX_PORTIONS_DISPENSED:
            raise PetlibroCommandError(
                f"Portions dispensed must be between 0 and {MAX_PORTIONS_DISPENSED}"
            )
        self._portions_dispensed = value
        self._food_changed()

    @callback
    def set_warn_portions(self, value: int) -> None:
        """Set how many portions since refill count as "getting low"."""
        if not MIN_WARN_PORTIONS <= value <= MAX_WARN_PORTIONS:
            raise PetlibroCommandError(
                f"Warn portions must be between {MIN_WARN_PORTIONS} and {MAX_WARN_PORTIONS}"
            )
        self._warn_portions = value
        self._food_changed()

    # ------------------------------------------------------------------
    # Feeding plans
    # ------------------------------------------------------------------
    #
    # The feeder keeps its schedule in flash and runs it on UTC. The vendor
    # cloud sends it the complete list (FEEDING_PLAN_SERVICE) whenever the app
    # changes something and again after every boot. Once a schedule has been
    # set from Home Assistant we play the cloud's part: the schedule is stored
    # in local time, converted to UTC when sent, and re-sent after a reboot,
    # when the device comes back online, and after each daylight saving change.

    @property
    def feeding_schedule_managed(self) -> bool:
        """Return True once a schedule has been set from Home Assistant."""
        return self._feeding_schedule is not None

    @property
    def feeding_schedule(self) -> list[dict[str, Any]]:
        """Return the stored schedule in local time (empty when unmanaged)."""
        if self._feeding_schedule is None:
            return []
        return self._feeding_schedule["plans"]

    async def _async_load_feeding_schedule(self) -> None:
        """Load the stored schedule, ignoring a file that no longer validates."""
        data = await self._plan_store.async_load()
        if not isinstance(data, dict):
            return
        try:
            plans = normalize_plans(data.get("plans"))
            synced = int(data["synced"])
            offset = int(data.get("offset", 0))
        except (KeyError, TypeError, ValueError, vol.Invalid) as err:
            _LOGGER.warning("Ignoring unreadable stored feeding schedule: %s", err)
            return
        self._feeding_schedule = {"plans": plans, "synced": synced, "offset": offset}

    @staticmethod
    def _utc_offset_seconds() -> int:
        """Return Home Assistant's current UTC offset in seconds."""
        offset = dt_util.now().utcoffset() or timedelta(0)
        return int(offset.total_seconds())

    def current_device_plans(self) -> list[dict[str, Any]]:
        """Return the schedule converted for the feeder at today's UTC offset.

        When the offset has changed since the schedule was last converted
        (daylight saving) the stored sync time moves forward too, the way the
        cloud stamps an edited plan.
        """
        schedule = self._feeding_schedule
        assert schedule is not None
        offset = self._utc_offset_seconds()
        if offset != schedule["offset"]:
            schedule["offset"] = offset
            schedule["synced"] = int(time.time() * 1000)
            self._plan_store.async_delay_save(lambda: self._feeding_schedule, 1)
        return to_device_plans(schedule["plans"], offset, schedule["synced"])

    async def async_set_feeding_plans(
        self, plans: list[dict[str, Any]], expect_ack: bool = True
    ) -> None:
        """Replace the schedule, save it and send it to the feeder.

        The schedule is saved before sending, so a feeder that is offline now
        still gets it when it reconnects.
        """
        self._feeding_schedule = {
            "plans": plans,
            "synced": int(time.time() * 1000),
            "offset": self._utc_offset_seconds(),
        }
        await self._plan_store.async_save(self._feeding_schedule)
        self._schedule_dst_resync()
        self._notify_plan_listeners()

        try:
            await self.async_push_feeding_plans(expect_ack=expect_ack)
        except PetlibroCommandError as err:
            raise PetlibroCommandError(
                f"{err}. The schedule was saved and will be sent when the "
                f"feeder next connects."
            ) from err

    def register_plan_listener(
        self, listener: Callable[[], None]
    ) -> Callable[[], None]:
        """Register a listener called when the stored schedule changes."""
        return self._register(self._plan_listeners, listener)

    @callback
    def _notify_plan_listeners(self) -> None:
        for listener in list(self._plan_listeners):
            listener()

    def plan_slot_count(self) -> int:
        """Return how many meal slots to create entities for.

        The configured number, or more if the stored schedule is longer, so a
        schedule set with the set_feeding_plans action always shows up.
        """
        configured = int(self.entry.options.get(CONF_PLAN_SLOTS, DEFAULT_PLAN_SLOTS))
        return max(1, min(MAX_FEEDING_PLANS, max(configured, len(self.feeding_schedule))))

    def plan_at(self, index: int) -> dict[str, Any] | None:
        """Return the stored plan in slot ``index`` (0-based), if there is one."""
        plans = self.feeding_schedule
        return plans[index] if 0 <= index < len(plans) else None

    async def async_update_plan(self, index: int, **changes: Any) -> None:
        """Change one field or more of the plan in slot ``index``.

        Missing slots up to ``index`` are created switched off. The change is
        saved and shown at once; the feeder is sent the schedule a few seconds
        after the last change, so editing several fields is one message.
        """
        if not 0 <= index < MAX_FEEDING_PLANS:
            raise PetlibroCommandError(f"Meal slot {index + 1} is out of range")

        plans = [dict(plan) for plan in self.feeding_schedule]
        while len(plans) <= index:
            plans.append(dict(NEW_PLAN_DEFAULTS))
        try:
            plans[index] = normalize_plan({**plans[index], **changes})
        except vol.Invalid as err:
            raise PetlibroCommandError(str(getattr(err, "msg", err))) from err

        self._feeding_schedule = {
            "plans": plans,
            "synced": int(time.time() * 1000),
            "offset": self._utc_offset_seconds(),
        }
        await self._plan_store.async_save(self._feeding_schedule)
        self._schedule_dst_resync()
        self._notify_plan_listeners()
        self._schedule_plan_push()

    @callback
    def _schedule_plan_push(self) -> None:
        """Send the schedule once edits have stopped for a moment."""
        if self._cancel_plan_push:
            self._cancel_plan_push()
        self._cancel_plan_push = async_call_later(
            self.hass, PLAN_EDIT_DEBOUNCE, self._plan_push_due
        )

    @callback
    def _plan_push_due(self, _now: Any) -> None:
        self._cancel_plan_push = None
        self._last_plan_push = 0.0
        self.hass.async_create_task(self._async_push_quietly("schedule edited"))

    async def async_push_feeding_plans(self, expect_ack: bool = True) -> None:
        """Send the stored schedule to the feeder as a FEEDING_PLAN_SERVICE."""
        if self._feeding_schedule is None:
            raise PetlibroCommandError(
                "No feeding schedule has been set from Home Assistant yet; "
                "call set_feeding_plans first"
            )
        self._last_plan_push = time.monotonic()
        device_plans = self.current_device_plans()
        await self.async_send_command(
            CMD_FEEDING_PLAN, expect_ack=expect_ack, plans=device_plans
        )
        _LOGGER.debug("Sent %d feeding plan(s) to the device", len(device_plans))

    async def _async_push_quietly(self, reason: str) -> None:
        """Push the schedule if one is managed; log instead of raising."""
        if self._feeding_schedule is None:
            return
        if time.monotonic() - self._last_plan_push < PLAN_PUSH_COOLDOWN:
            return
        try:
            await self.async_push_feeding_plans()
        except PetlibroCommandError as err:
            _LOGGER.warning("Could not send the feeding schedule (%s): %s", reason, err)

    @callback
    def _schedule_dst_resync(self) -> None:
        """Arrange to convert and re-send the schedule after the next DST change."""
        if self._cancel_dst_resync:
            self._cancel_dst_resync()
            self._cancel_dst_resync = None
        if self._feeding_schedule is None:
            return

        transitions = _dst_transitions(dt_util.now().tzinfo, time.time(), count=1)
        if not transitions:
            return
        when = dt_util.utc_from_timestamp(transitions[0][1] / 1000 + DST_RESYNC_DELAY)
        self._cancel_dst_resync = async_track_point_in_utc_time(
            self.hass, self._dst_resync_due, when
        )

    @callback
    def _dst_resync_due(self, _now: Any) -> None:
        """Daylight saving just changed: send the schedule again."""
        self._cancel_dst_resync = None
        self.hass.async_create_task(self._async_dst_resync())

    async def _async_dst_resync(self) -> None:
        """Convert the schedule at the new offset and re-send it."""
        self._last_plan_push = 0.0
        await self._async_push_quietly("daylight saving change")
        self._schedule_dst_resync()

    # ------------------------------------------------------------------
    # Availability
    # ------------------------------------------------------------------

    @callback
    def _note_message(self) -> None:
        """Mark the device as alive and restart the silence timer."""
        if self._cancel_availability:
            self._cancel_availability()

        self._cancel_availability = async_call_later(
            self.hass, AVAILABILITY_TIMEOUT, self._availability_timeout
        )

        if self._available:
            return

        self._available = True
        _LOGGER.debug("Device %s is online", self.entry.data[CONF_SERIAL])
        self._notify_availability()

        # We may have missed the boot-time state push while it was away.
        self.hass.async_create_task(self.async_request_state())
        self.hass.async_create_task(self._async_push_quietly("device online"))

    @callback
    def _availability_timeout(self, _now: Any) -> None:
        """Mark the device as unavailable after a period of silence."""
        self._cancel_availability = None
        if not self._available:
            return

        self._available = False
        _LOGGER.debug(
            "No message from %s %s in %ss, marking unavailable",
            self.entry.data[CONF_MODEL],
            self.entry.data[CONF_SERIAL],
            AVAILABILITY_TIMEOUT,
        )
        self._notify_availability()

    @callback
    def _notify_availability(self) -> None:
        """Push the current availability to every listener."""
        for listener in list(self._availability_listeners):
            listener(self._available)

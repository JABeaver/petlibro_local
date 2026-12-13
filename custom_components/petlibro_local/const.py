"""Constants for the Petlibro Local integration."""

from homeassistant.const import Platform

DOMAIN = "petlibro_local"

CONF_MODEL = "model"
CONF_SERIAL = "serial"
CONF_FEEDING_PLAN_REPLY = "feeding_plan_reply"

DEFAULT_FEEDING_PLAN_REPLY = "ack_only"
FEEDING_PLAN_REPLY_EMPTY = "empty"
FEEDING_PLAN_REPLY_OPTIONS = [DEFAULT_FEEDING_PLAN_REPLY, FEEDING_PLAN_REPLY_EMPTY]


def get_topics(model: str, serial: str) -> dict[str, str]:
    base = f"dl/{model}/{serial}/device"
    return {
        "event": f"{base}/event/post",
        "heartbeat": f"{base}/heart/post",
        "ntp": f"{base}/ntp/post",
        "service_ack": f"{base}/service/post",
        "command": f"{base}/service/sub",
        "event_ack": f"{base}/event/sub",
        "ntp_reply": f"{base}/ntp/sub",
    }


SERVICE_SEND_COMMAND = "send_command"
SERVICE_FEED = "feed"
ATTR_CMD = "cmd"
ATTR_PAYLOAD = "payload"
ATTR_PORTIONS = "portions"
ATTR_WAIT_FOR_ACK = "wait_for_ack"

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.SENSOR,
    Platform.SWITCH,
]

# Commands we send to the device (device/service/sub)
CMD_ATTR_SET = "ATTR_SET_SERVICE"
CMD_ATTR_GET = "ATTR_GET_SERVICE"
CMD_MANUAL_FEEDING = "MANUAL_FEEDING_SERVICE"
CMD_DEVICE_REBOOT = "DEVICE_REBOOT"

# Events the device sends us (device/event/post)
CMD_ATTR_PUSH = "ATTR_PUSH_EVENT"
CMD_GRAIN_OUTPUT = "GRAIN_OUTPUT_EVENT"
CMD_DEVICE_START = "DEVICE_START_EVENT"
CMD_GET_FEEDING_PLAN = "GET_FEEDING_PLAN_EVENT"

# Other
CMD_HEARTBEAT = "HEARTBEAT"
CMD_NTP = "NTP"

# GRAIN_OUTPUT_EVENT execution steps
GRAIN_STEP_END = "GRAIN_END"

# The device heartbeats about every 60s. Give it three misses before we call
# it gone, so a single dropped packet does not flap every entity.
AVAILABILITY_TIMEOUT = 210

# How long to wait for the device's ack on device/service/post before telling
# the user the command did not land.
COMMAND_ACK_TIMEOUT = 8

# Number of recently seen (cmd, msgId, execStep) tuples remembered so that the
# device's retransmissions get re-acked but not processed twice.
SEEN_EVENT_CACHE_SIZE = 64

# Maintenance timestamps tracked by Home Assistant (the device has no such
# attribute -- these are bookkeeping for the human).
MAINTENANCE_LAST_CLEANED = "last_cleaned"
MAINTENANCE_LAST_REFILL = "last_refill"
MAINTENANCE_KEYS = [MAINTENANCE_LAST_CLEANED, MAINTENANCE_LAST_REFILL]

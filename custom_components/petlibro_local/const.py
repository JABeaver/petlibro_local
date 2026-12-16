"""Constants for the Petlibro Local integration."""

from homeassistant.const import Platform

DOMAIN = "petlibro_local"

CONF_MODEL = "model"
CONF_SERIAL = "serial"
CONF_FEEDING_PLAN_REPLY = "feeding_plan_reply"

# How the integration answers the device's GET_FEEDING_PLAN_EVENT.
#   ack_only -> {"code": 0} with no "plans" key: stops the retries without
#               asserting anything about the on-device schedule.
#   empty    -> {"code": 0, "plans": []}: also clears the schedule stored on
#               the device, so only Home Assistant feeds it.
FEEDING_PLAN_REPLY_ACK_ONLY = "ack_only"
FEEDING_PLAN_REPLY_EMPTY = "empty"
FEEDING_PLAN_REPLY_OPTIONS = [FEEDING_PLAN_REPLY_ACK_ONLY, FEEDING_PLAN_REPLY_EMPTY]
DEFAULT_FEEDING_PLAN_REPLY = FEEDING_PLAN_REPLY_ACK_ONLY

TOPIC_BASE = "dl/{model}/{serial}/device"

# Device -> broker
TOPIC_EVENT_SUFFIX = "/event/post"
TOPIC_HEARTBEAT_SUFFIX = "/heart/post"
TOPIC_NTP_SUFFIX = "/ntp/post"
TOPIC_SERVICE_ACK_SUFFIX = "/service/post"

# Broker -> device
TOPIC_COMMAND_SUFFIX = "/service/sub"
TOPIC_EVENT_ACK_SUFFIX = "/event/sub"
TOPIC_NTP_REPLY_SUFFIX = "/ntp/sub"


def get_topics(model: str, serial: str) -> dict[str, str]:
    """Build MQTT topics from model and serial."""
    base = TOPIC_BASE.format(model=model, serial=serial)
    return {
        # inbound (the device publishes here, we subscribe)
        "event": base + TOPIC_EVENT_SUFFIX,
        "heartbeat": base + TOPIC_HEARTBEAT_SUFFIX,
        "ntp": base + TOPIC_NTP_SUFFIX,
        "service_ack": base + TOPIC_SERVICE_ACK_SUFFIX,
        # outbound (we publish here, the device subscribes)
        "command": base + TOPIC_COMMAND_SUFFIX,
        "event_ack": base + TOPIC_EVENT_ACK_SUFFIX,
        "ntp_reply": base + TOPIC_NTP_REPLY_SUFFIX,
    }


SERVICE_SEND_COMMAND = "send_command"
SERVICE_FEED = "feed"
SERVICE_SET_FEEDING_PLANS = "set_feeding_plans"
SERVICE_GET_FEEDING_PLANS = "get_feeding_plans"
SERVICE_SYNC_FEEDING_PLANS = "sync_feeding_plans"
ATTR_CMD = "cmd"
ATTR_PLANS = "plans"
ATTR_PAYLOAD = "payload"
ATTR_PORTIONS = "portions"
ATTR_WAIT_FOR_ACK = "wait_for_ack"

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

# Commands we send to the device (device/service/sub)
CMD_ATTR_SET = "ATTR_SET_SERVICE"
CMD_ATTR_GET = "ATTR_GET_SERVICE"
CMD_MANUAL_FEEDING = "MANUAL_FEEDING_SERVICE"
CMD_DEVICE_REBOOT = "DEVICE_REBOOT"
CMD_FEEDING_PLAN = "FEEDING_PLAN_SERVICE"

# Events the device sends us (device/event/post)
CMD_ATTR_PUSH = "ATTR_PUSH_EVENT"
CMD_GRAIN_OUTPUT = "GRAIN_OUTPUT_EVENT"
CMD_DEVICE_START = "DEVICE_START_EVENT"
CMD_DEVICE_LOG_REPORT = "DEVICE_LOG_REPORT_EVENT"
CMD_GET_FEEDING_PLAN = "GET_FEEDING_PLAN_EVENT"
CMD_DETECTION_EVENT = "DETECTION_EVENT"

# Other
CMD_HEARTBEAT = "HEARTBEAT"
CMD_NTP = "NTP"

# GRAIN_OUTPUT_EVENT execution steps
GRAIN_STEP_START = "GRAIN_START"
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

# ---------------------------------------------------------------------------
# Feeding plans managed by Home Assistant
# ---------------------------------------------------------------------------

STORAGE_VERSION = 1

# Plan ids we hand the feeder are PLAN_ID_BASE + position in the schedule. The
# vendor cloud uses ids around 3.3 million; ours sit well clear of those.
PLAN_ID_BASE = 9_000_000

MAX_FEEDING_PLANS = 10
MAX_PORTIONS = 10
MAX_AUDIO_TIMES = 5

# The feeder runs plans on UTC. After a daylight saving change the schedule is
# converted again and re-sent, this long after the change has happened.
DST_RESYNC_DELAY = 120

# Do not push the schedule again within this many seconds of the last push.
PLAN_PUSH_COOLDOWN = 10

# Editing a schedule from the entities sends it once, this many seconds after
# the last change, so changing a time and a portion count is one message.
PLAN_EDIT_DEBOUNCE = 3

# How many meal slots get entities (time, portions, days, enabled each).
CONF_PLAN_SLOTS = "feeding_plan_slots"
DEFAULT_PLAN_SLOTS = 4

# ---------------------------------------------------------------------------
# Food level
# ---------------------------------------------------------------------------

# The feeder's low food sensor: ATTR_PUSH_EVENT / ATTR_GET carry
# "surplusGrain": true while there is enough food and false when it runs low.
ATTR_SURPLUS_GRAIN = "surplusGrain"

# Largest value the portions-since-refill counter can be set to by hand.
MAX_PORTIONS_DISPENSED = 100_000

# The dashboard card turns yellow once this many portions have been dispensed
# since the last refill. Settable from Home Assistant (number entity).
DEFAULT_WARN_PORTIONS = 60
MIN_WARN_PORTIONS = 1
MAX_WARN_PORTIONS = 1000

# ---------------------------------------------------------------------------
# Blueprints
# ---------------------------------------------------------------------------

# Automation blueprints shipped in blueprints/automation/ are copied to
# <config>/blueprints/automation/petlibro_local/ when the integration starts.
# A copy that still carries this marker is kept up to date on upgrades; delete
# the marker line from a copy to keep your own edits.
BLUEPRINT_MARKER = "# managed-by: petlibro_local"

"""Feeding schedule helpers for the Petlibro Local integration.

Home Assistant keeps the schedule the way people think about it: local clock
times, local weekdays, portions. The feeder wants something different. It runs
every plan on **UTC**, so a plan for 20:00 Pacific has to be sent as 04:00 on
the following UTC day. The functions here convert between the two and validate
what comes in from a service call.

Weekdays are numbered 1 (Monday) to 7 (Sunday), which is what the vendor's own
plan lists use (``repeatDay`` is ``[1, 2, 3, 4, 5, 6, 7]`` for every day).
"""
from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from .const import MAX_AUDIO_TIMES, MAX_FEEDING_PLANS, MAX_PORTIONS, PLAN_ID_BASE

ALL_DAYS = [1, 2, 3, 4, 5, 6, 7]

_DAY_NAMES = {
    "mon": 1, "monday": 1,
    "tue": 2, "tues": 2, "tuesday": 2,
    "wed": 3, "wednesday": 3,
    "thu": 4, "thur": 4, "thurs": 4, "thursday": 4,
    "fri": 5, "friday": 5,
    "sat": 6, "saturday": 6,
    "sun": 7, "sunday": 7,
}

_TIME_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})(?::\d{2})?\s*$")

_ALLOWED_KEYS = {"time", "days", "portions", "audio", "audio_times", "enabled"}

# What a slot holds before anything has been entered. It starts switched off,
# so creating a slot never makes the feeder dispense anything by itself.
NEW_PLAN_DEFAULTS: dict[str, Any] = {
    "time": "08:00",
    "days": ALL_DAYS,
    "portions": 1,
    "audio": False,
    "audio_times": 2,
    "enabled": False,
}

# Choices for the "days" select entity. Any other set of days is "custom",
# which can be set with the set_feeding_plans action but not from the select.
DAY_CHOICES: dict[str, list[int]] = {
    "every_day": ALL_DAYS,
    "weekdays": [1, 2, 3, 4, 5],
    "weekends": [6, 7],
    "mon": [1],
    "tue": [2],
    "wed": [3],
    "thu": [4],
    "fri": [5],
    "sat": [6],
    "sun": [7],
}
CUSTOM_DAYS = "custom"


def _parse_time(value: Any) -> str:
    """Return a local clock time as a zero padded ``HH:MM`` string."""
    if hasattr(value, "hour") and hasattr(value, "minute"):
        hour, minute = value.hour, value.minute
    elif isinstance(value, str):
        match = _TIME_RE.match(value)
        if not match:
            raise vol.Invalid(f"'{value}' is not a time like \"07:30\"")
        hour, minute = int(match.group(1)), int(match.group(2))
    elif isinstance(value, int) and not isinstance(value, bool):
        # Unquoted 07:30 in YAML is read as the number 450.
        raise vol.Invalid(
            f"time {value} was read as a number; put it in quotes, like \"07:30\""
        )
    else:
        raise vol.Invalid(f"{value!r} is not a time like \"07:30\"")

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise vol.Invalid(f"{hour:02d}:{minute:02d} is not a valid time of day")
    return f"{hour:02d}:{minute:02d}"


def _parse_day(value: Any) -> int:
    """Return a weekday number 1 (Monday) to 7 (Sunday)."""
    if isinstance(value, bool):
        raise vol.Invalid(f"{value!r} is not a day of the week")
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        number = int(value)
        if 1 <= number <= 7:
            return number
        raise vol.Invalid("day numbers run from 1 (Monday) to 7 (Sunday)")
    if isinstance(value, str) and value.strip().lower() in _DAY_NAMES:
        return _DAY_NAMES[value.strip().lower()]
    raise vol.Invalid(f"'{value}' is not a day of the week")


def _parse_int(value: Any, name: str, low: int, high: int) -> int:
    if isinstance(value, bool):
        raise vol.Invalid(f"{name} must be a whole number")
    try:
        number = int(value)
    except (TypeError, ValueError) as err:
        raise vol.Invalid(f"{name} must be a whole number") from err
    if not low <= number <= high:
        raise vol.Invalid(f"{name} must be between {low} and {high}")
    return number


def _parse_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    raise vol.Invalid(f"{name} must be true or false")


def normalize_plan(raw: Any) -> dict[str, Any]:
    """Validate one plan and fill in defaults."""
    if not isinstance(raw, dict):
        raise vol.Invalid("each plan must be a mapping with time and portions")
    unknown = set(raw) - _ALLOWED_KEYS
    if unknown:
        raise vol.Invalid(
            f"unknown plan field(s): {', '.join(sorted(unknown))} "
            f"(allowed: {', '.join(sorted(_ALLOWED_KEYS))})"
        )
    for required in ("time", "portions"):
        if required not in raw:
            raise vol.Invalid(f"each plan needs a '{required}'")

    days_raw = raw.get("days", ALL_DAYS)
    if not isinstance(days_raw, (list, tuple)):
        days_raw = [days_raw]
    days = sorted({_parse_day(day) for day in days_raw})
    if not days:
        raise vol.Invalid("a plan needs at least one day")

    return {
        "time": _parse_time(raw["time"]),
        "days": days,
        "portions": _parse_int(raw["portions"], "portions", 1, MAX_PORTIONS),
        "audio": _parse_bool(raw.get("audio", False), "audio"),
        "audio_times": _parse_int(
            raw.get("audio_times", 2), "audio_times", 1, MAX_AUDIO_TIMES
        ),
        "enabled": _parse_bool(raw.get("enabled", True), "enabled"),
    }


def normalize_plans(value: Any) -> list[dict[str, Any]]:
    """Validate a whole schedule (the ``plans`` field of the service call)."""
    if value is None:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise vol.Invalid("plans must be a list")
    if len(value) > MAX_FEEDING_PLANS:
        raise vol.Invalid(f"at most {MAX_FEEDING_PLANS} plans are supported")
    plans = []
    for index, raw in enumerate(value, start=1):
        try:
            plans.append(normalize_plan(raw))
        except vol.Invalid as err:
            raise vol.Invalid(f"plan {index}: {getattr(err, 'msg', err)}") from err
    return plans


def to_device_plans(
    plans: list[dict[str, Any]], utc_offset_seconds: int, sync_ms: int
) -> list[dict[str, Any]]:
    """Convert the local schedule to the feeder's UTC ``plans`` list.

    Disabled plans are left out, exactly as the vendor cloud leaves out a plan
    that is switched off in the app. A plan keeps the id of its position in the
    stored schedule, so toggling one plan does not renumber the others.
    """
    offset_minutes = utc_offset_seconds // 60
    device_plans = []
    for index, plan in enumerate(plans):
        if not plan["enabled"]:
            continue
        hour, minute = (int(part) for part in plan["time"].split(":"))
        # Local minutes since midnight, moved to UTC. The day carries over when
        # the result falls outside 00:00-23:59.
        day_shift, utc_minutes = divmod(hour * 60 + minute - offset_minutes, 1440)
        utc_days = sorted({(day - 1 + day_shift) % 7 + 1 for day in plan["days"]})
        device_plans.append(
            {
                "planId": PLAN_ID_BASE + index + 1,
                "executionTime": f"{utc_minutes // 60:02d}:{utc_minutes % 60:02d}",
                "repeatDay": utc_days,
                "enableAudio": plan["audio"],
                "audioTimes": plan["audio_times"],
                "grainNum": plan["portions"],
                "syncTime": sync_ms,
            }
        )
    return device_plans


def describe_plans(plans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the stored schedule with each plan's id, for the get service."""
    return [{"plan_id": PLAN_ID_BASE + index + 1, **plan} for index, plan in enumerate(plans)]


def days_to_choice(days: list[int]) -> str:
    """Return the select option that matches a set of days, or "custom"."""
    wanted = sorted(set(days))
    for key, value in DAY_CHOICES.items():
        if wanted == value:
            return key
    return CUSTOM_DAYS


def choice_to_days(choice: str) -> list[int] | None:
    """Return the days for a select option, or None for "custom"."""
    days = DAY_CHOICES.get(choice)
    return list(days) if days is not None else None

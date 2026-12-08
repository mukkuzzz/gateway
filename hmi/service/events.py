"""Event capture and classification for the HMI service.

Events come from the real RouteEngine and adapter log records.  The service
never invents a successful forwarding event: only a real ``Forwarded`` record
is classified as success.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import traceback
from collections import deque
from datetime import datetime, timezone

FORWARD_RE = re.compile(
    r"^Forwarded route=(\S+) (source|destination)->(source|destination) value=(.+)$"
)
WRITE_FAILED_RE = re.compile(
    r"^Write failed: route=(\S+) destination=(source|destination)"
)
READ_FAILED_RE = re.compile(
    r"^Read failed: route=(\S+) side=(source|destination)"
)
CAN_DECODE_FAILED_RE = re.compile(r"^CAN decode failed: route=(\S+)")
CAN_RECEIVER_FAILED_RE = re.compile(r"^CAN receiver failed: (\S+)")
CONNECTED_RE = re.compile(r"^Connected: (\S+) \(([^)]+)\)$")
CONNECTION_FAILED_RE = re.compile(r"^Connection failed: (\S+)$")
COULD_NOT_CONNECT_RE = re.compile(r"^Could not connect: (\S+)$")
CAN_CONNECTED_RE = re.compile(r"^CAN connection established: (\S+) \(([^)]+)\)$")
CAN_CONNECTION_ERROR_RE = re.compile(r"^CAN connection error on (\S+): (.*)$")
BACNET_INITIALIZED_RE = re.compile(r"^BACnet connection initialized: (\S+)$")
BACNET_UNAVAILABLE_RE = re.compile(
    r"^BACnet connection marked unavailable: (\S+)$"
)
ENGINE_STARTED_RE = re.compile(r"^Route engine started with (\d+) workers$")

KNOWN_LOGGERS = {
    "route_engine",
    "gateway",
    "can_adapter",
    "bacnet_adapter",
}

HMI_LOGGER_PREFIXES = ("hmi",)

EVENT_HISTORY_LIMIT = 200


def utc_timestamp(epoch=None):
    moment = (
        datetime.fromtimestamp(epoch, tz=timezone.utc)
        if epoch is not None
        else datetime.now(timezone.utc)
    )
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def clock_timestamp(epoch=None):
    moment = (
        datetime.fromtimestamp(epoch, tz=timezone.utc)
        if epoch is not None
        else datetime.now(timezone.utc)
    )
    return moment.strftime("%H:%M:%S")


def _number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return text

    if not math.isfinite(value):
        return text

    if value.is_integer():
        return int(value)

    return value


def _exception_text(record):
    if not record.exc_info:
        return ""

    exc_type, exc_value, _ = record.exc_info
    if exc_type is None:
        return ""

    return "".join(
        traceback.format_exception_only(exc_type, exc_value)
    ).strip()


def _is_known_logger(name):
    if name in KNOWN_LOGGERS:
        return True

    return name.startswith("adapters.")


def parse_record(record):
    """Classify one logging record, or return None when it is not relevant."""

    name = record.name

    if name.startswith(HMI_LOGGER_PREFIXES):
        return None

    if not _is_known_logger(name) and record.levelno < logging.WARNING:
        return None

    message = record.getMessage()
    timestamp = utc_timestamp(record.created)
    clock = clock_timestamp(record.created)

    match = FORWARD_RE.match(message)
    if match:
        route_id, source_side, destination_side, value = match.groups()
        return {
            "kind": "forwarded",
            "category": "forwarded",
            "level": "success",
            "route_id": route_id,
            "side": source_side,
            "destination_side": destination_side,
            "direction": f"{source_side}->{destination_side}",
            "value": _number(value),
            "message": message,
            "timestamp": timestamp,
            "clock": clock,
        }

    match = WRITE_FAILED_RE.match(message)
    if match:
        route_id, destination_side = match.groups()
        source_side = "source" if destination_side == "destination" else "destination"
        detail = _exception_text(record)
        return {
            "kind": "write_failed",
            "category": "write_failed",
            "level": "error",
            "route_id": route_id,
            "side": source_side,
            "destination_side": destination_side,
            "direction": f"{source_side}->{destination_side}",
            "value": None,
            "message": message,
            "detail": detail,
            "timestamp": timestamp,
            "clock": clock,
        }

    match = READ_FAILED_RE.match(message)
    if match:
        route_id, side = match.groups()
        return {
            "kind": "read_failed",
            "category": "read_failed",
            "level": "warning",
            "route_id": route_id,
            "side": side,
            "message": message,
            "detail": _exception_text(record),
            "timestamp": timestamp,
            "clock": clock,
        }

    match = CAN_DECODE_FAILED_RE.match(message)
    if match:
        return {
            "kind": "can_decode_failed",
            "category": "read_failed",
            "level": "warning",
            "route_id": match.group(1),
            "message": message,
            "detail": _exception_text(record),
            "timestamp": timestamp,
            "clock": clock,
        }

    match = CAN_RECEIVER_FAILED_RE.match(message)
    if match:
        return {
            "kind": "can_receiver_failed",
            "category": "connection",
            "level": "error",
            "connection": match.group(1),
            "message": message,
            "detail": _exception_text(record),
            "timestamp": timestamp,
            "clock": clock,
        }

    match = CONNECTED_RE.match(message)
    if match:
        return {
            "kind": "connected",
            "category": "connection",
            "level": "info",
            "connection": match.group(1),
            "protocol": match.group(2),
            "message": message,
            "timestamp": timestamp,
            "clock": clock,
        }

    match = CONNECTION_FAILED_RE.match(message)
    if match:
        return {
            "kind": "connection_failed",
            "category": "connection",
            "level": "error",
            "connection": match.group(1),
            "message": message,
            "timestamp": timestamp,
            "clock": clock,
        }

    match = COULD_NOT_CONNECT_RE.match(message)
    if match:
        return {
            "kind": "connection_failed",
            "category": "connection",
            "level": "error",
            "connection": match.group(1),
            "message": message,
            "detail": _exception_text(record),
            "timestamp": timestamp,
            "clock": clock,
        }

    match = CAN_CONNECTED_RE.match(message)
    if match:
        return {
            "kind": "connected",
            "category": "connection",
            "level": "info",
            "connection": match.group(1),
            "interface": match.group(2),
            "message": message,
            "timestamp": timestamp,
            "clock": clock,
        }

    match = CAN_CONNECTION_ERROR_RE.match(message)
    if match:
        return {
            "kind": "connection_error",
            "category": "connection",
            "level": "error",
            "connection": match.group(1),
            "message": message,
            "detail": match.group(2),
            "timestamp": timestamp,
            "clock": clock,
        }

    match = BACNET_INITIALIZED_RE.match(message)
    if match:
        return {
            "kind": "connected",
            "category": "connection",
            "level": "info",
            "connection": match.group(1),
            "message": message,
            "timestamp": timestamp,
            "clock": clock,
        }

    match = BACNET_UNAVAILABLE_RE.match(message)
    if match:
        return {
            "kind": "connection_error",
            "category": "connection",
            "level": "error",
            "connection": match.group(1),
            "message": message,
            "timestamp": timestamp,
            "clock": clock,
        }

    match = ENGINE_STARTED_RE.match(message)
    if match:
        return {
            "kind": "engine_started",
            "category": "lifecycle",
            "level": "info",
            "workers": int(match.group(1)),
            "message": message,
            "timestamp": timestamp,
            "clock": clock,
        }

    if message.startswith("Route engine stopped"):
        return {
            "kind": "engine_stopped",
            "category": "lifecycle",
            "level": "info",
            "message": message,
            "timestamp": timestamp,
            "clock": clock,
        }

    if message.startswith("Industrial gateway"):
        return {
            "kind": "gateway",
            "category": "lifecycle",
            "level": "info" if record.levelno < logging.ERROR else "error",
            "message": message,
            "timestamp": timestamp,
            "clock": clock,
        }

    if record.levelno >= logging.WARNING:
        return {
            "kind": "system",
            "category": "system",
            "level": "error" if record.levelno >= logging.ERROR else "warning",
            "logger": name,
            "message": message,
            "detail": _exception_text(record),
            "timestamp": timestamp,
            "clock": clock,
        }

    return None


class EventLog:
    """Bounded, thread-safe in-memory event history."""

    def __init__(self, limit=EVENT_HISTORY_LIMIT):
        self._events = deque(maxlen=limit)
        self._lock = threading.Lock()
        self._sequence = 0

    def add(
        self,
        *,
        level,
        category,
        message,
        route_id=None,
        route_name=None,
        timestamp=None,
        clock=None,
        **extra,
    ):
        with self._lock:
            self._sequence += 1
            event = {
                "seq": self._sequence,
                "timestamp": timestamp or utc_timestamp(),
                "clock": clock or clock_timestamp(),
                "level": level,
                "category": category,
                "route_id": route_id,
                "route": route_name,
                "message": message,
            }
            event.update(extra)
            self._events.append(event)
            return event

    def add_parsed(self, parsed, route_name=None):
        event = {
            key: value
            for key, value in parsed.items()
            if key not in ("kind",)
        }
        return self.add(
            level=parsed.get("level", "info"),
            category=parsed.get("category", "system"),
            message=parsed.get("message", ""),
            route_id=parsed.get("route_id"),
            route_name=route_name,
            timestamp=parsed.get("timestamp"),
            clock=parsed.get("clock"),
            **{
                key: value
                for key, value in event.items()
                if key
                not in {
                    "level",
                    "category",
                    "message",
                    "route_id",
                    "timestamp",
                    "clock",
                }
            },
        )

    def recent(self, limit=60):
        with self._lock:
            events = list(self._events)

        events.reverse()
        return events[: max(0, int(limit))]

    def clear(self):
        with self._lock:
            self._events.clear()
            self._sequence = 0

    def __len__(self):
        with self._lock:
            return len(self._events)


class LogCaptureHandler(logging.Handler):
    """Forward relevant gateway log records to a parsed-record callback."""

    def __init__(self, on_parsed, route_names=None):
        super().__init__(level=logging.INFO)
        self.on_parsed = on_parsed
        self.route_names = route_names or {}

    def emit(self, record):
        try:
            parsed = parse_record(record)
            if parsed is None:
                return

            self.on_parsed(parsed)

        except Exception:  # noqa: BLE001 - a logging handler must not raise
            self.handleError(record)


def install_log_capture(on_parsed, route_names=None):
    """Attach a capture handler to the root logger.

    ``on_parsed`` is called with the classified record.  The caller owns the
    handler and can remove it with :func:`remove_log_capture`.
    """

    handler = LogCaptureHandler(on_parsed, route_names=route_names)
    logging.getLogger().addHandler(handler)
    return handler


def remove_log_capture(handler):
    if handler is None:
        return
    logging.getLogger().removeHandler(handler)

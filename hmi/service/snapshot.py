"""Thread-safe route/event snapshot for the HMI service.

The snapshot combines:

* real engine-observed values (``RouteEngine.last_values``),
* real engine forwarding/failure log records,
* independent destination readbacks obtained by the service, and
* static conversion metadata from the validated configuration.

A route is only marked verified when a destination readback matches the value
the real engine reported as forwarded.  A changed source value or a write
attempt alone never produces a PASS.
"""

from __future__ import annotations

import math
import threading
from copy import deepcopy

from .events import EventLog, utc_timestamp
from .routes import route_lookup
from .transport import PROTOCOL_LABELS

VERIFY_REL_TOL = 1e-5
VERIFY_ABS_TOL = 1e-4

PROTOCOL_ORDER = ("bacnet_ip", "modbus_rtu", "can")

STATUS_IDLE = "idle"
STATUS_OBSERVED = "observed"
STATUS_FORWARDED = "forwarded"
STATUS_VERIFIED = "verified"
STATUS_MISMATCH = "mismatch"
STATUS_FAILED = "failed"


def values_match(first, second):
    """Compare two engineering values without manufacturing a success."""

    if first is None or second is None:
        return False

    if isinstance(first, bool) or isinstance(second, bool):
        return first == second

    try:
        first_number = float(first)
        second_number = float(second)
    except (TypeError, ValueError):
        return first == second

    if not math.isfinite(first_number) or not math.isfinite(second_number):
        return False

    return math.isclose(
        first_number,
        second_number,
        rel_tol=VERIFY_REL_TOL,
        abs_tol=VERIFY_ABS_TOL,
    )


def _initial_route_state():
    return {
        "side_values": {
            "source": {"value": None, "timestamp": None},
            "destination": {"value": None, "timestamp": None},
        },
        "last_attempt": None,
        "last_success": None,
        "last_failure": None,
        "readbacks": {"source": None, "destination": None},
        "attempts": 0,
        "successes": 0,
        "failures": 0,
        "last_error": None,
    }


def _direction_sides(direction):
    if direction == "destination->source":
        return "destination", "source"

    return "source", "destination"


def _format_value(value):
    if value is None:
        return "—"

    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.4f}".rstrip("0").rstrip(".")

    return str(value)


def _newer(first, second):
    """True when ISO timestamp ``first`` is not older than ``second``."""

    return first is not None and (second is None or first >= second)


class SnapshotStore:
    def __init__(
        self,
        config,
        definitions,
        transport,
        config_meta=None,
        event_log=None,
    ):
        self.config = config
        self.definitions = definitions
        self.by_id = route_lookup(definitions)
        self.mode = "live"
        self.transport = transport
        self.config_meta = config_meta or {}
        self.event_log = event_log or EventLog()

        self._lock = threading.RLock()
        self._state = "stopped"
        self._error = None
        self._warning = None
        self._started_at = None
        self._started_at_epoch = None
        self._workers = 0
        self._transfers = 0

        self.route_names = {
            definition["id"]: definition["name"]
            for definition in definitions
        }

        self.route_states = {
            definition["id"]: _initial_route_state()
            for definition in definitions
        }

        self._connections = self._initial_connections()

    # ------------------------------------------------------------------
    # Construction helpers
    # ------------------------------------------------------------------

    def _initial_connections(self):
        connections = []

        for protocol in PROTOCOL_ORDER:
            for name, settings in self.config.get("connections", {}).items():
                if settings.get("protocol") != protocol:
                    continue

                transport_key = {
                    "bacnet_ip": "bacnet",
                    "modbus_rtu": "modbus",
                    "can": "can",
                }[protocol]
                transport = self.transport.get(transport_key, {})

                connections.append(
                    {
                        "name": name,
                        "protocol": protocol,
                        "label": PROTOCOL_LABELS.get(protocol, protocol),
                        "connected": False,
                        "transport": transport,
                    }
                )

        return connections

    # ------------------------------------------------------------------
    # Lifecycle / connection state
    # ------------------------------------------------------------------

    def set_gateway_state(
        self,
        state,
        *,
        error=None,
        started_at=None,
        started_at_epoch=None,
        workers=0,
        warning=None,
    ):
        with self._lock:
            self._state = state
            self._error = error
            self._workers = workers
            self._warning = warning

            if state == "running":
                self._started_at = started_at
                self._started_at_epoch = started_at_epoch
            elif state in ("stopped", "error"):
                self._started_at = None
                self._started_at_epoch = None
                self._workers = 0

    def set_connections(self, connections):
        with self._lock:
            self._connections = deepcopy(connections)

    def set_transport(self, transport):
        with self._lock:
            self.transport = deepcopy(transport)

    def add_service_event(self, level, message, category="lifecycle", **extra):
        return self.event_log.add(
            level=level,
            category=category,
            message=message,
            **extra,
        )

    # ------------------------------------------------------------------
    # Real engine/log observations
    # ------------------------------------------------------------------

    def note_source(self, route_id, side, value, timestamp=None):
        definition = self.by_id.get(route_id)
        if definition is None or side not in ("source", "destination"):
            return

        timestamp = timestamp or utc_timestamp()

        with self._lock:
            state = self.route_states[route_id]
            current = state["side_values"][side]

            if current["value"] is not None and values_match(
                current["value"], value
            ):
                current["timestamp"] = timestamp
                return

            current["value"] = value
            current["timestamp"] = timestamp
            route_name = definition["name"]

        label = (
            definition["source"]["summary"]
            if side == "source"
            else definition["destination"]["summary"]
        )
        self.event_log.add(
            level="info",
            category="source",
            message=(
                f"{route_name} {side} observed "
                f"{label} = {_format_value(value)}"
            ),
            route_id=route_id,
            route_name=route_name,
            side=side,
            value=value,
            timestamp=timestamp,
        )

    def note_forwarded(self, route_id, direction, value, timestamp=None, message=None):
        definition = self.by_id.get(route_id)
        if definition is None:
            return

        timestamp = timestamp or utc_timestamp()
        source_side, destination_side = _direction_sides(direction)
        route_name = definition["name"]

        with self._lock:
            state = self.route_states[route_id]
            attempt = {
                "success": True,
                "direction": direction,
                "source_side": source_side,
                "destination_side": destination_side,
                "value": value,
                "timestamp": timestamp,
                "error": None,
            }
            state["last_attempt"] = attempt
            state["last_success"] = attempt
            state["attempts"] += 1
            state["successes"] += 1
            state["last_error"] = None
            self._transfers += 1
            state["side_values"][source_side] = {
                "value": value,
                "timestamp": timestamp,
            }

        self.event_log.add(
            level="success",
            category="forwarded",
            message=(
                message
                or (
                    f"{route_name} forwarded "
                    f"{source_side} → {destination_side}: "
                    f"{_format_value(value)}"
                )
            ),
            route_id=route_id,
            route_name=route_name,
            side=source_side,
            destination_side=destination_side,
            direction=direction,
            value=value,
            timestamp=timestamp,
        )

    def note_failure(
        self,
        route_id,
        direction,
        error,
        timestamp=None,
        message=None,
    ):
        definition = self.by_id.get(route_id)
        if definition is None:
            return

        timestamp = timestamp or utc_timestamp()
        source_side, destination_side = _direction_sides(direction)
        route_name = definition["name"]

        with self._lock:
            state = self.route_states[route_id]
            attempt = {
                "success": False,
                "direction": direction,
                "source_side": source_side,
                "destination_side": destination_side,
                "value": None,
                "timestamp": timestamp,
                "error": error or "write failed",
            }
            state["last_attempt"] = attempt
            state["last_failure"] = attempt
            state["attempts"] += 1
            state["failures"] += 1
            state["last_error"] = attempt["error"]

        self.event_log.add(
            level="error",
            category="write_failed",
            message=(
                message
                or (
                    f"{route_name} write failed "
                    f"{source_side} → {destination_side}"
                )
            ),
            route_id=route_id,
            route_name=route_name,
            side=source_side,
            destination_side=destination_side,
            direction=direction,
            detail=attempt["error"],
            timestamp=timestamp,
        )

    def note_readback(
        self,
        route_id,
        side,
        *,
        value=None,
        timestamp=None,
        source="",
        independent_raw=None,
        error=None,
        independent=True,
    ):
        definition = self.by_id.get(route_id)
        if definition is None or side not in ("source", "destination"):
            return

        timestamp = timestamp or utc_timestamp()

        with self._lock:
            state = self.route_states[route_id]
            previous = state["readbacks"][side]
            state["readbacks"][side] = {
                "value": value,
                "timestamp": timestamp,
                "source": source,
                "independent_raw": independent_raw,
                "error": error,
                "independent": independent,
            }

        previous_error = previous.get("error") if previous else None

        if error and not previous_error:
            self.event_log.add(
                level="warning",
                category="readback",
                message=(
                    f"{definition['name']} {side} readback unavailable: "
                    f"{error}"
                ),
                route_id=route_id,
                route_name=definition["name"],
                side=side,
                detail=error,
                timestamp=timestamp,
            )
        elif not error and previous_error:
            self.event_log.add(
                level="info",
                category="readback",
                message=(
                    f"{definition['name']} {side} readback recovered"
                ),
                route_id=route_id,
                route_name=definition["name"],
                side=side,
                timestamp=timestamp,
            )

    def on_parsed(self, parsed):
        """Apply a parsed log record to route state or the event history."""

        route_id = parsed.get("route_id")
        kind = parsed.get("kind")

        if route_id is not None:
            definition = self.by_id.get(route_id)
            if definition is None:
                route_id = None

        if kind == "forwarded" and route_id is not None:
            self.note_forwarded(
                route_id,
                parsed["direction"],
                parsed.get("value"),
                timestamp=parsed.get("timestamp"),
                message=parsed.get("message"),
            )
            return

        if kind == "write_failed" and route_id is not None:
            self.note_failure(
                route_id,
                parsed["direction"],
                parsed.get("detail") or parsed.get("message"),
                timestamp=parsed.get("timestamp"),
                message=parsed.get("message"),
            )
            return

        route_name = self.route_names.get(route_id) if route_id else None
        self.event_log.add_parsed(parsed, route_name=route_name)

    # ------------------------------------------------------------------
    # Route views
    # ------------------------------------------------------------------

    def _route_view(self, definition, state):
        route_id = definition["id"]
        last_success = state["last_success"]
        last_failure = state["last_failure"]
        last_attempt = state["last_attempt"]

        if last_attempt is not None:
            direction = last_attempt["direction"]
        elif last_success is not None:
            direction = last_success["direction"]
        else:
            direction = "source->destination"

        active_source_side, active_destination_side = _direction_sides(direction)

        readback = state["readbacks"].get(active_destination_side)

        failed_latest = (
            last_failure is not None
            and (
                last_success is None
                or last_failure["timestamp"] >= last_success["timestamp"]
            )
        )

        if failed_latest:
            verification = "failed"
        elif last_success is not None:
            if (
                readback is None
                or readback.get("value") is None
                or readback.get("error")
                or not readback.get("independent", False)
            ):
                verification = "unavailable"
            elif readback["timestamp"] < last_success["timestamp"]:
                verification = "pending"
            elif values_match(readback["value"], last_success["value"]):
                verification = "verified"
            else:
                verification = "mismatch"
        else:
            verification = "none"

        source_observed = (
            state["side_values"]["source"]["value"] is not None
            or state["side_values"]["destination"]["value"] is not None
        )

        if failed_latest:
            status = STATUS_FAILED
        elif verification == "verified":
            status = STATUS_VERIFIED
        elif verification == "mismatch":
            status = STATUS_MISMATCH
        elif last_success is not None:
            status = STATUS_FORWARDED
        elif source_observed:
            status = STATUS_OBSERVED
        else:
            status = STATUS_IDLE

        active_source = definition[active_source_side]
        active_destination = definition[active_destination_side]

        readback_view = None
        if readback is not None:
            readback_view = deepcopy(readback)
            readback_view["active_side"] = active_destination_side
            readback_view["available"] = (
                readback.get("value") is not None
                and not readback.get("error")
            )
            readback_view["status"] = verification

        last_error = None
        if last_failure is not None and last_failure.get("error"):
            last_error = last_failure.get("error")
        elif readback is not None and readback.get("error"):
            last_error = readback["error"]

        # The engine only records the side it reads.  For a one-way route the
        # destination is therefore never in ``last_values`` even though the
        # service has an independent destination readback.  The active
        # destination is best represented by that readback; the source is
        # best represented by the engine observation.  Mark the origin so the
        # HMI never implies the engine observed a side it did not observe.
        side_display = {}
        for side in ("source", "destination"):
            observed = state["side_values"][side]
            side_readback = state["readbacks"].get(side)
            readback_available = (
                side_readback is not None
                and side_readback.get("value") is not None
                and not side_readback.get("error")
            )
            engine_available = observed["value"] is not None

            prefer_readback = (
                readback_available
                if side == active_destination_side
                else not engine_available
            )

            if prefer_readback and readback_available:
                side_display[side] = (
                    side_readback["value"],
                    side_readback.get("timestamp"),
                    "readback",
                )
            elif engine_available:
                side_display[side] = (
                    observed["value"],
                    observed["timestamp"],
                    "engine",
                )
            elif readback_available:
                side_display[side] = (
                    side_readback["value"],
                    side_readback.get("timestamp"),
                    "readback",
                )
            else:
                side_display[side] = (None, None, "none")

        return {
            "id": route_id,
            "name": definition["name"],
            "pairing": definition["pairing"],
            "direction": definition["direction"],
            "source": deepcopy(definition["source"]),
            "destination": deepcopy(definition["destination"]),
            "conversion": deepcopy(definition["conversion"]),
            "controls": deepcopy(definition["controls"]),
            "source_value": side_display["source"][0],
            "source_timestamp": side_display["source"][1],
            "source_value_source": side_display["source"][2],
            "destination_value": side_display["destination"][0],
            "destination_timestamp": side_display["destination"][1],
            "destination_value_source": side_display["destination"][2],
            "active_direction": direction,
            "active_pairing": (
                f"{active_source['protocol_label']} → "
                f"{active_destination['protocol_label']}"
            ),
            "active_direction_label": (
                f"{active_source['protocol_label']} "
                f"{active_source['summary']} → "
                f"{active_destination['protocol_label']} "
                f"{active_destination['summary']}"
            ),
            "forwarded": deepcopy(last_success),
            "attempted": deepcopy(last_attempt),
            "readback": readback_view,
            "verification": verification,
            "status": status,
            "pass": status == STATUS_VERIFIED,
            "attempts": state["attempts"],
            "successes": state["successes"],
            "failures": state["failures"],
            "last_error": last_error,
        }

    # ------------------------------------------------------------------
    # Snapshot
    # ------------------------------------------------------------------

    def snapshot(self, events_limit=60):
        import time

        with self._lock:
            state = self._state
            error = self._error
            warning = self._warning
            started_at = self._started_at
            started_at_epoch = self._started_at_epoch
            workers = self._workers
            transfers = self._transfers
            connections = deepcopy(self._connections)
            transport = deepcopy(self.transport)
            config_meta = deepcopy(self.config_meta)
            routes = [
                self._route_view(definition, self.route_states[definition["id"]])
                for definition in self.definitions
            ]

        uptime = None
        if started_at_epoch is not None:
            uptime = max(0.0, round(time.time() - started_at_epoch, 1))

        return {
            "service": {
                "name": "gateway-hmi",
                "version": 1,
                "time": utc_timestamp(),
                "mode": self.mode,
            },
            "config": config_meta,
            "gateway": {
                "state": state,
                "error": error,
                "warning": warning,
                "started_at": started_at,
                "uptime_s": uptime,
                "workers": workers,
                "transfers": transfers,
                "mode": self.mode,
            },
            "transport": transport,
            "connections": connections,
            "routes": routes,
            "events": self.event_log.recent(events_limit),
            "controls": {
                "start": state in ("stopped", "error"),
                "stop": state in ("running",),
            },
        }

    def route_definitions(self):
        with self._lock:
            return deepcopy(self.definitions)

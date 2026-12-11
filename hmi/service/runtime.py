"""Single-owner live Gateway runtime for the HMI service.

Exactly one real Gateway instance is owned by this process, loaded from the
explicitly supplied configuration path.  There is no demo mode, no simulator
fallback, no virtual CAN transport and no configuration discovery.
"""

from __future__ import annotations

import hashlib
import logging
import math
import threading
import time
from pathlib import Path

from .events import install_log_capture, remove_log_capture, utc_timestamp
from .routes import build_route_definitions
from .snapshot import PROTOCOL_ORDER, SnapshotStore
from .transport import (
    bacnet_info,
    can_info,
    modbus_info,
)

logger = logging.getLogger(__name__)

MONITOR_INTERVAL = 1.0


class RuntimeConflict(Exception):
    """The requested lifecycle transition conflicts with the current state."""


class RuntimeNotRunning(Exception):
    """A runtime operation needs a running Gateway."""


def _default_gateway_factory(config_path):
    from gateway import Gateway

    return Gateway(config_path)


def reject_virtual_can(config):
    """Refuse vcan or any virtual CAN interface in the main configuration."""

    for name, settings in config.get("connections", {}).items():
        if settings.get("protocol") != "can":
            continue

        interface = settings.get("interface") or ""

        if str(interface).startswith("vcan"):
            raise ValueError(
                f"Connection '{name}' uses virtual CAN interface "
                f"{interface!r}; vcan is not permitted. Configure a real "
                "SocketCAN interface such as can0."
            )


def config_metadata(path):
    path = Path(path).resolve()
    data = path.read_bytes()
    stat = path.stat()

    return {
        "path": str(path),
        "name": path.name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": stat.st_size,
        "mtime": utc_timestamp(stat.st_mtime),
    }


def _no_can_info():
    return {
        "mode": "none",
        "channel": "",
        "label": "CAN not configured",
        "simulated": False,
        "physical": False,
        "end_to_end_verified": False,
        "note": "No CAN connection in this configuration.",
    }


def _no_modbus_info():
    return {
        "mode": "none",
        "port": "",
        "label": "Modbus not configured",
        "simulated": False,
        "physical": False,
        "note": "No Modbus RTU connection in this configuration.",
    }


def _no_bacnet_info():
    return {
        "mode": "none",
        "address": "",
        "label": "BACnet not configured",
        "simulated": False,
        "physical": False,
        "note": "No BACnet/IP connection in this configuration.",
    }


def _transport_for_connection(settings):
    protocol = settings.get("protocol")

    if protocol == "modbus_rtu":
        return modbus_info(settings.get("port"))

    if protocol == "bacnet_ip":
        return bacnet_info(settings.get("local_address"))

    if protocol == "can":
        return can_info(settings.get("interface"))

    return {}


def _live_transport_info(config):
    modbus = None
    bacnet = None
    can = None

    for settings in config.get("connections", {}).values():
        protocol = settings.get("protocol")

        if protocol == "modbus_rtu" and modbus is None:
            modbus = modbus_info(settings.get("port"))

        if protocol == "bacnet_ip" and bacnet is None:
            bacnet = bacnet_info(settings.get("local_address"))

        if protocol == "can" and can is None:
            can = can_info(settings.get("interface"))

    return {
        "mode": "live",
        "modbus": modbus or _no_modbus_info(),
        "bacnet": bacnet or _no_bacnet_info(),
        "can": can or _no_can_info(),
    }


class GatewayRuntime:
    def __init__(
        self,
        *,
        config_path,
        gateway_factory=None,
    ):
        if not config_path:
            raise ValueError(
                "An explicit gateway configuration path is required"
            )

        path = Path(config_path).expanduser().resolve()

        if not path.is_file():
            raise FileNotFoundError(
                f"Gateway configuration does not exist: {path}"
            )

        from config_validator import load_and_validate_config

        self._config_path = str(path)
        self._config_meta = config_metadata(path)
        self._config = load_and_validate_config(self._config_path)
        reject_virtual_can(self._config)

        self.mode = "live"
        self._gateway_factory = gateway_factory or _default_gateway_factory

        self._transport = _live_transport_info(self._config)
        definitions = build_route_definitions(self._config)

        self.store = SnapshotStore(
            self._config,
            definitions,
            transport=self._transport,
            config_meta=self._config_meta,
        )

        self._lock = threading.RLock()
        self._gateway = None
        self._busy = False
        self._state = "stopped"
        self._error = None
        self._warning = None
        self._started_at = None
        self._started_at_epoch = None

        self._connection_errors = {}

        self._monitor_stop = threading.Event()
        self._monitor_thread = None

        self._log_handler = install_log_capture(
            self._on_parsed,
            route_names=self.store.route_names,
        )

    # ------------------------------------------------------------------
    # Public lifecycle
    # ------------------------------------------------------------------

    def start(self):
        with self._lock:
            if self._busy or self._gateway is not None:
                raise RuntimeConflict(
                    "A Gateway runtime is already starting or running"
                )

            self._busy = True
            self._state = "starting"
            self._error = None
            self._warning = None
            self.store.set_gateway_state("starting")
            self.store.add_service_event(
                "info",
                f"Starting Gateway from {self._config_meta['name']}",
            )

        gateway = None

        try:
            gateway = self._gateway_factory(self._config_path)

            started = gateway.engine.start()

            if not started:
                raise RuntimeError(
                    "Gateway did not start any route workers. Check the "
                    "configured connections and physical devices."
                )

            missing = self._missing_connections(gateway)
            warning = None

            if missing:
                warning = (
                    "Connections not established: " + ", ".join(missing)
                )

            started_at = utc_timestamp()
            started_at_epoch = time.time()

            with self._lock:
                self._gateway = gateway
                self._state = "running"
                self._started_at = started_at
                self._started_at_epoch = started_at_epoch
                self._busy = False
                self._error = None
                self._warning = warning

            workers = len(gateway.engine.threads)
            self.store.set_gateway_state(
                "running",
                started_at=started_at,
                started_at_epoch=started_at_epoch,
                workers=workers,
                warning=warning,
            )
            self.store.set_connections(self._connections(gateway))
            self.store.set_transport(self._transport_top())

            self.store.add_service_event(
                "success",
                f"Gateway running with {workers} route workers",
            )

            if warning:
                self.store.add_service_event(
                    "warning",
                    warning,
                    category="connection",
                )

            self._start_monitor()
            return self.snapshot()

        except Exception as exc:  # noqa: BLE001 - lifecycle reports the cause
            logger.exception("Gateway runtime start failed")

            if gateway is not None:
                try:
                    gateway.stop()
                except Exception:
                    logger.exception("Error stopping partially started Gateway")

            with self._lock:
                self._gateway = None
                self._busy = False
                self._state = "error"
                self._error = str(exc)
                self._warning = None
                self._started_at = None
                self._started_at_epoch = None

            self.store.set_gateway_state("error", error=str(exc))
            self.store.set_connections(self._connections(None))
            self.store.add_service_event(
                "error",
                f"Gateway start failed: {exc}",
            )
            raise

    def stop(self):
        with self._lock:
            if self._busy:
                raise RuntimeConflict(
                    "The Gateway runtime is busy starting or stopping"
                )

            if self._gateway is None and self._state == "stopped":
                return self.snapshot()

            self._busy = True
            self._state = "stopping"
            self.store.set_gateway_state("stopping")
            self.store.add_service_event("info", "Stopping Gateway")

            gateway = self._gateway
            self._gateway = None

        try:
            self._stop_monitor()

            if gateway is not None:
                gateway.stop()

            with self._lock:
                self._state = "stopped"
                self._busy = False
                self._error = None
                self._warning = None
                self._started_at = None
                self._started_at_epoch = None

            self.store.set_gateway_state("stopped")
            self.store.set_connections(self._connections(None))
            self.store.add_service_event("info", "Gateway stopped")
            return self.snapshot()

        except Exception as exc:  # noqa: BLE001 - lifecycle reports the cause
            logger.exception("Gateway runtime stop failed")

            with self._lock:
                self._state = "error"
                self._busy = False
                self._error = str(exc)
                self._warning = None
                self._started_at = None
                self._started_at_epoch = None

            self.store.set_gateway_state("error", error=str(exc))
            self.store.set_connections(self._connections(None))
            self.store.add_service_event(
                "error",
                f"Gateway stop failed: {exc}",
            )
            raise

    def close(self):
        try:
            if self._gateway is not None or self._state == "running":
                self.stop()
        finally:
            remove_log_capture(self._log_handler)
            self._log_handler = None

    # ------------------------------------------------------------------
    # Queries and controls
    # ------------------------------------------------------------------

    def snapshot(self, events_limit=60):
        with self._lock:
            gateway = self._gateway

        if gateway is not None:
            self.store.set_connections(self._connections(gateway))
            self.store.set_transport(self._transport_top())

        return self.store.snapshot(events_limit)

    def source(self, route_id, side, value):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError("Source value must be a finite number")

        with self._lock:
            gateway = self._gateway
            state = self._state

        if gateway is None or state != "running":
            raise RuntimeNotRunning("Gateway is not running")

        definition = self.store.by_id.get(route_id)

        if definition is None:
            raise KeyError(f"Unknown route: {route_id}")

        control = next(
            (
                item
                for item in definition.get("controls", [])
                if item["side"] == side
            ),
            None,
        )

        if control is None:
            raise ValueError(
                f"{definition['name']} has no writable endpoint on {side}"
            )

        minimum = control.get("min")
        maximum = control.get("max")

        if minimum is not None and value < minimum:
            raise ValueError(
                f"Value {value} is below the supported minimum {minimum}"
            )

        if maximum is not None and value > maximum:
            raise ValueError(
                f"Value {value} is above the supported maximum {maximum}"
            )

        endpoint = definition[side]["endpoint"]

        self._inject_live(gateway, control["kind"], endpoint, value)

        self.store.add_service_event(
            "info",
            f"{definition['name']} {side} set to {value}",
            category="source_control",
            route_id=route_id,
            route_name=definition["name"],
            side=side,
            value=value,
        )

        return {
            "route": definition["name"],
            "route_id": route_id,
            "side": side,
            "value": value,
        }

    # ------------------------------------------------------------------
    # Connection view
    # ------------------------------------------------------------------

    def _missing_connections(self, gateway):
        missing = []

        for name, settings in self._config.get("connections", {}).items():
            adapter = gateway.adapters.get(settings.get("protocol"))

            try:
                connected = bool(
                    adapter is not None
                    and adapter.is_connected(name)
                )
            except Exception:
                connected = False

            if not connected:
                missing.append(name)

        return missing

    def _connections(self, gateway):
        connections = []

        with self._lock:
            errors = dict(self._connection_errors)

        for protocol in PROTOCOL_ORDER:
            for name, settings in self._config.get("connections", {}).items():
                if settings.get("protocol") != protocol:
                    continue

                connected = False

                if gateway is not None:
                    adapter = gateway.adapters.get(protocol)
                    try:
                        connected = bool(
                            adapter is not None
                            and adapter.is_connected(name)
                        )
                    except Exception:
                        connected = False

                if protocol == "modbus_rtu":
                    state_text = (
                        "serial port open"
                        if connected
                        else "serial port unavailable"
                    )
                elif protocol == "can":
                    state_text = (
                        "SocketCAN socket open"
                        if connected
                        else "SocketCAN socket unavailable"
                    )
                else:
                    state_text = (
                        "local BACnet stack initialized"
                        if connected
                        else "BACnet stack not initialized"
                    )

                connections.append(
                    {
                        "name": name,
                        "protocol": protocol,
                        "label": {
                            "bacnet_ip": "BACnet/IP",
                            "modbus_rtu": "Modbus RTU",
                            "can": "CAN",
                        }[protocol],
                        "connected": connected,
                        "state_text": state_text,
                        "error": errors.get(name),
                        "transport": _transport_for_connection(settings),
                    }
                )

        return connections

    def _transport_top(self):
        transport = {
            "mode": "live",
            "modbus": None,
            "bacnet": None,
            "can": None,
        }

        for settings in self._config.get("connections", {}).values():
            protocol = settings.get("protocol")

            if protocol == "modbus_rtu" and transport["modbus"] is None:
                transport["modbus"] = modbus_info(settings.get("port"))

            if protocol == "bacnet_ip" and transport["bacnet"] is None:
                transport["bacnet"] = bacnet_info(settings.get("local_address"))

            if protocol == "can" and transport["can"] is None:
                transport["can"] = can_info(settings.get("interface"))

        transport["modbus"] = transport["modbus"] or _no_modbus_info()
        transport["bacnet"] = transport["bacnet"] or _no_bacnet_info()
        transport["can"] = transport["can"] or _no_can_info()
        return transport

    def _inject_live(self, gateway, kind, endpoint, value):
        if kind == "modbus_write":
            gateway.adapters["modbus_rtu"].write(endpoint, value)
            return

        if kind == "bacnet_write":
            gateway.adapters["bacnet_ip"].write(endpoint, value)
            return

        if kind == "can_frame":
            gateway.adapters["can"].write(endpoint, value)
            return

        raise ValueError(
            f"Control {kind} is not supported"
        )

    # ------------------------------------------------------------------
    # Log-derived connection errors
    # ------------------------------------------------------------------

    def _on_parsed(self, parsed):
        name = parsed.get("connection")
        kind = parsed.get("kind")

        if name:
            if kind == "connected":
                with self._lock:
                    self._connection_errors.pop(name, None)
            elif kind in (
                "connection_failed",
                "connection_error",
                "can_receiver_failed",
            ):
                detail = (
                    parsed.get("detail")
                    or parsed.get("message")
                    or "connection failed"
                )
                with self._lock:
                    self._connection_errors[name] = str(detail)

        self.store.on_parsed(parsed)

    # ------------------------------------------------------------------
    # Background monitor
    # ------------------------------------------------------------------

    def _start_monitor(self):
        self._stop_monitor()
        self._monitor_stop.clear()
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop,
            name="hmi-runtime-monitor",
            daemon=True,
        )
        self._monitor_thread.start()

    def _stop_monitor(self):
        self._monitor_stop.set()

        if self._monitor_thread is not None:
            self._monitor_thread.join(timeout=5)
            self._monitor_thread = None

    def _monitor_loop(self):
        while not self._monitor_stop.is_set():
            with self._lock:
                gateway = self._gateway

            if gateway is None:
                break

            try:
                self._monitor_once(gateway)
            except Exception:
                logger.exception("HMI monitor iteration failed")

            self._monitor_stop.wait(MONITOR_INTERVAL)

    def _monitor_once(self, gateway):
        engine = gateway.engine

        with engine.state_lock:
            last_values = dict(engine.last_values)

        for (route_id, side), value in last_values.items():
            if route_id in self.store.by_id and side in (
                "source",
                "destination",
            ):
                self.store.note_source(route_id, side, value)

        for definition in self.store.definitions:
            sides = (
                ["destination"]
                if definition["direction"] == "one_way"
                else ["source", "destination"]
            )

            for side in sides:
                try:
                    readback = self._live_readback(
                        definition,
                        side,
                        gateway,
                    )

                except Exception as exc:  # noqa: BLE001 - report honestly
                    self.store.note_readback(
                        definition["id"],
                        side,
                        value=None,
                        source="readback failed",
                        error=f"{type(exc).__name__}: {exc}",
                        independent=False,
                    )
                    continue

                if readback.get("error"):
                    self.store.note_readback(
                        definition["id"],
                        side,
                        value=None,
                        timestamp=readback.get("timestamp"),
                        source=readback.get("source", "readback"),
                        independent_raw=readback.get("independent_raw"),
                        error=readback["error"],
                        independent=readback.get("independent", False),
                    )
                    continue

                self.store.note_readback(
                    definition["id"],
                    side,
                    value=readback.get("value"),
                    timestamp=readback.get("timestamp"),
                    source=readback.get("source", "readback"),
                    independent_raw=readback.get("independent_raw"),
                    independent=readback.get("independent", False),
                )

        self.store.set_connections(self._connections(gateway))
        self.store.set_transport(self._transport_top())

    def _live_readback(self, definition, side, gateway):
        """Live readback is a production read, not an independent check."""

        endpoint = definition[side]["endpoint"]
        protocol = definition[side]["protocol"]

        if protocol == "modbus_rtu":
            value = gateway.adapters["modbus_rtu"].read(endpoint)
            return {
                "value": value,
                "timestamp": utc_timestamp(),
                "source": "production Modbus read (not independent)",
                "independent_raw": None,
                "independent": False,
            }

        if protocol == "bacnet_ip":
            value = gateway.adapters["bacnet_ip"].read(endpoint)
            return {
                "value": value,
                "timestamp": utc_timestamp(),
                "source": "production BACnet read (not independent)",
                "independent_raw": None,
                "independent": False,
            }

        return {
            "value": None,
            "timestamp": utc_timestamp(),
            "source": "independent CAN readback unavailable",
            "independent_raw": None,
            "independent": False,
            "error": (
                "Independent CAN readback is unavailable; the HMI does not "
                "claim destination verification"
            ),
        }

"""Single-owner Gateway runtime for the HMI service.

Exactly one real Gateway instance is owned by this process.  Starting a second
instance while one is running is rejected.  A separately running
``gateway.py`` process is not detected; the service README documents that the
service must be the only owner of the configured buses.
"""

from __future__ import annotations

import logging
import math
import threading
import time

from .events import install_log_capture, remove_log_capture, utc_timestamp
from .routes import DEMO_ROUTE_ORDER, build_route_definitions
from .snapshot import PROTOCOL_ORDER, SnapshotStore
from .transport import (
    can_info,
    bacnet_info,
    detect_can_transport,
    modbus_info,
)

logger = logging.getLogger(__name__)

MONITOR_INTERVAL = 0.5


class RuntimeConflict(Exception):
    """The requested lifecycle transition conflicts with the current state."""


class RuntimeNotRunning(Exception):
    """A runtime operation needs a running Gateway."""


def _default_gateway_factory(config_path):
    from gateway import Gateway

    return Gateway(config_path)


def _default_demo_factory(config, can_transport):
    from .demo import DemoEnvironment

    return DemoEnvironment(config, can_transport)


def _no_can_info():
    return {
        "mode": "none",
        "channel": "",
        "label": "CAN not configured",
        "simulated": True,
        "physical": False,
        "socketcan_tested": False,
        "verified": False,
        "note": "No CAN connection in this configuration.",
    }


def _live_transport_info(config):
    modbus_port = None
    bacnet_address = None
    can_interface = None

    for connection in config.get("connections", {}).values():
        protocol = connection.get("protocol")

        if protocol == "modbus_rtu" and modbus_port is None:
            modbus_port = connection.get("port")

        if protocol == "bacnet_ip" and bacnet_address is None:
            bacnet_address = connection.get("local_address")

        if protocol == "can" and can_interface is None:
            can_interface = connection.get("interface")

    return {
        "mode": "live",
        "modbus": (
            modbus_info(False, modbus_port)
            if modbus_port
            else {
                "label": "Modbus not configured",
                "simulated": False,
                "physical": False,
                "port": "",
            }
        ),
        "bacnet": (
            bacnet_info(False, bacnet_address)
            if bacnet_address
            else {
                "label": "BACnet not configured",
                "simulated": False,
                "physical": False,
                "address": "",
            }
        ),
        "can": (
            can_info("socketcan", can_interface)
            if can_interface
            else _no_can_info()
        ),
    }


class GatewayRuntime:
    def __init__(
        self,
        *,
        mode="demo",
        config_path=None,
        can_transport="auto",
        can_interface="vcan0",
        demo_factory=None,
        gateway_factory=None,
    ):
        if mode not in ("demo", "live"):
            raise ValueError("mode must be demo or live")

        self.mode = mode
        self._config_path = config_path
        self._gateway_factory = gateway_factory or _default_gateway_factory
        self._demo_factory = demo_factory or _default_demo_factory

        if mode == "demo":
            self._can_transport = detect_can_transport(
                can_transport,
                can_interface,
            )
            from .demo import build_demo_config, demo_transport_info

            self._config = build_demo_config(
                self._can_transport["channel"]
            )
            self._transport = demo_transport_info(self._can_transport)
            definitions = build_route_definitions(
                self._config,
                DEMO_ROUTE_ORDER,
                demo=True,
            )
        else:
            from config_validator import load_and_validate_config

            path = config_path or "config/gateway.yaml"
            self._config = load_and_validate_config(path)
            self._config_path = path
            self._can_transport = None
            self._transport = _live_transport_info(self._config)
            definitions = build_route_definitions(
                self._config,
                demo=False,
            )

        self.store = SnapshotStore(
            self._config,
            definitions,
            mode=mode,
            transport=self._transport,
        )

        self._lock = threading.RLock()
        self._gateway = None
        self._demo = None
        self._busy = False
        self._state = "stopped"
        self._error = None
        self._started_at = None
        self._started_at_epoch = None

        self._monitor_stop = threading.Event()
        self._monitor_thread = None

        self._log_handler = install_log_capture(
            self.store.on_parsed,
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
            self.store.set_gateway_state("starting")
            self.store.add_service_event(
                "info",
                f"Starting Gateway ({self.mode} mode)",
            )

        demo = None
        gateway = None

        try:
            if self.mode == "demo":
                demo = self._demo_factory(
                    self._config,
                    self._can_transport,
                )
                config_path = demo.start()
            else:
                config_path = self._config_path

            gateway = self._gateway_factory(config_path)

            if demo is not None:
                demo.configure_gateway(gateway)

            started = gateway.engine.start()

            if not started:
                raise RuntimeError(
                    "Gateway did not start any route workers"
                )

            missing = self._missing_connections(gateway)

            if missing:
                raise RuntimeError(
                    "Connections not established: " + ", ".join(missing)
                )

            if demo is not None:
                demo.after_engine_start()

            started_at = utc_timestamp()
            started_at_epoch = time.time()

            with self._lock:
                self._gateway = gateway
                self._demo = demo
                self._state = "running"
                self._started_at = started_at
                self._started_at_epoch = started_at_epoch
                self._busy = False
                self._error = None

            workers = len(gateway.engine.threads)
            self.store.set_gateway_state(
                "running",
                started_at=started_at,
                started_at_epoch=started_at_epoch,
                workers=workers,
            )
            self.store.set_connections(self._connections(gateway))
            self.store.add_service_event(
                "success",
                f"Gateway running with {workers} route workers",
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

            if demo is not None:
                try:
                    demo.stop()
                except Exception:
                    logger.exception("Error stopping partially started demo")

            with self._lock:
                self._gateway = None
                self._demo = None
                self._busy = False
                self._state = "error"
                self._error = str(exc)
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
            demo = self._demo
            self._gateway = None
            self._demo = None

        try:
            self._stop_monitor()

            if gateway is not None:
                gateway.stop()

            if demo is not None:
                demo.stop()

            with self._lock:
                self._state = "stopped"
                self._busy = False
                self._error = None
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
            demo = self._demo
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
                f"{definition['name']} has no writable source on {side}"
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

        if demo is not None:
            demo.inject(definition, side, value)
        else:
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

        for protocol in PROTOCOL_ORDER:
            transport_key = {
                "bacnet_ip": "bacnet",
                "modbus_rtu": "modbus",
                "can": "can",
            }[protocol]
            transport = self._transport.get(transport_key, {})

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
                        "transport": transport,
                    }
                )

        return connections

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
            f"Source control {kind} is not available in live mode"
        )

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
                demo = self._demo

            if gateway is None:
                break

            try:
                self._monitor_once(gateway, demo)
            except Exception:
                logger.exception("HMI monitor iteration failed")

            self._monitor_stop.wait(MONITOR_INTERVAL)

    def _monitor_once(self, gateway, demo):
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
                    if demo is not None:
                        readback = demo.readback(
                            definition,
                            side,
                            gateway,
                        )
                    else:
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
            "source": "independent CAN readback not configured",
            "independent_raw": None,
            "independent": False,
            "error": (
                "Independent CAN readback is unavailable in live mode"
            ),
        }

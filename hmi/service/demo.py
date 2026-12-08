"""Demo environment for the HMI service.

The demo reuses the existing audit-controlled Modbus and BACnet simulators and
creates an independent CAN peer.  The production Gateway, RouteEngine and
adapters are used unchanged.  The only test-only transport substitution is the
python-can virtual fallback, which is used only when SocketCAN is unavailable
and is always labelled as such.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import can
import yaml

from adapters.can_adapter import CANAdapter
from hmi.service.transport import (
    DEFAULT_VIRTUAL_CAN_CHANNEL,
    bacnet_info,
    can_info,
    modbus_info,
)

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "audit" / "harness"

if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

from bacnet_audit import IndependentBACnetClient  # noqa: E402
from controlled_bacnet_sim import ControlledBACnetSimulator  # noqa: E402
from controlled_modbus_slave import ControlledModbusSlave  # noqa: E402

logger = logging.getLogger(__name__)

TMP = Path("/tmp/gateway-hmi")
MODBUS_SIM = str(TMP / "modbus-sim")
MODBUS_GW = str(TMP / "modbus-gw")

# The audit harness' independent BACnet client uses this remote address.  The
# HMI demo therefore uses the same loopback BACnet ports and must not run at
# the same time as audit/run_route_demo.sh.
BACNET_SIM_ADDRESS = "127.0.0.1/8:47808"
BACNET_GW_ADDRESS = "127.0.0.1/8:47809"
BACNET_CLIENT_ADDRESS = "127.0.0.1/8:47810"
BACNET_REMOTE_ADDRESS = "127.0.0.1:47808"

CAN_INTERFACE_DEFAULT = "vcan0"


def endpoint_modbus(
    device,
    address,
    datatype="uint16",
    register_type="holding_register",
    scale=1,
    offset=0,
):
    return {
        "device": device,
        "register_type": register_type,
        "address": address,
        "datatype": datatype,
        "scale": scale,
        "offset": offset,
    }


def endpoint_bacnet(
    device,
    object_type,
    instance,
    datatype="real",
    scale=1,
    offset=0,
):
    return {
        "device": device,
        "object_type": object_type,
        "object_instance": instance,
        "property": "present-value",
        "datatype": datatype,
        "scale": scale,
        "offset": offset,
    }


def endpoint_can(
    device,
    can_id,
    datatype="uint16",
    offset=0,
    byte_order="big_endian",
    payload_length=8,
    signal_scale=1,
    signal_offset=0,
):
    return {
        "device": device,
        "can_id": can_id,
        "frame_format": "standard",
        "payload_length": payload_length,
        "signal": {
            "datatype": datatype,
            "byte_offset": offset,
            "length": 1 if datatype == "uint8" else 2,
            "byte_order": byte_order,
            "scale": signal_scale,
            "offset": signal_offset,
        },
    }


def build_demo_config(can_channel=CAN_INTERFACE_DEFAULT, log_dir=None):
    """Build the six-route demo config used by the real Gateway."""

    log_dir = Path(log_dir or TMP)

    return {
        "connections": {
            "modbus_bus": {
                "protocol": "modbus_rtu",
                "port": MODBUS_GW,
                "baudrate": 9600,
                "parity": "N",
                "stopbits": 1,
                "bytesize": 8,
                "timeout_ms": 1000,
                "retries": 1,
            },
            "can_bus": {
                "protocol": "can",
                "interface": can_channel,
                "bitrate": 500000,
            },
            "bacnet_network": {
                "protocol": "bacnet_ip",
                "local_address": BACNET_GW_ADDRESS,
                "local_device_instance": 9000,
            },
        },
        "devices": {
            "plc": {"connection": "modbus_bus", "slave_id": 1},
            "motor_controller": {"connection": "can_bus"},
            "building_controller": {
                "connection": "bacnet_network",
                "device_instance": 1001,
                "remote_address": BACNET_REMOTE_ADDRESS,
            },
        },
        "routes": {
            "r1_bacnet_temp_to_modbus": {
                "direction": "one_way",
                "source": endpoint_bacnet(
                    "building_controller", "analog-input", 1
                ),
                "destination": endpoint_modbus("plc", 3, scale=100),
            },
            "r6_modbus_to_bacnet": {
                "direction": "one_way",
                "source": endpoint_modbus("plc", 2, scale=100),
                "destination": endpoint_bacnet(
                    "building_controller", "analog-value", 3
                ),
            },
            "r2_modbus_pressure_to_can": {
                "direction": "one_way",
                "source": endpoint_modbus("plc", 1),
                "destination": endpoint_can("motor_controller", 0x101),
            },
            "r5_bidirectional_modbus_can": {
                "direction": "bidirectional",
                "conflict_policy": "last_received_wins",
                "source": endpoint_modbus("plc", 5),
                "destination": endpoint_can("motor_controller", 0x200),
            },
            "r3_can_speed_to_bacnet": {
                "direction": "one_way",
                "source": endpoint_can("motor_controller", 0x102),
                "destination": endpoint_bacnet(
                    "building_controller", "analog-value", 2
                ),
            },
            "r7_bacnet_to_can": {
                "direction": "one_way",
                "source": endpoint_bacnet(
                    "building_controller", "analog-input", 2
                ),
                "destination": endpoint_can(
                    "motor_controller", 0x103, signal_scale=100
                ),
            },
        },
        "logging": {
            "level": "INFO",
            "file": str(log_dir / "gateway.log"),
            "max_bytes": 5242880,
            "backup_count": 3,
        },
        "monitoring": {
            "health_check_interval_ms": 1000,
            "stale_after_ms": 3000,
            "reconnect_interval_ms": 5000,
        },
    }


def demo_transport_info(can_transport):
    return {
        "mode": "demo",
        "modbus": modbus_info(True, MODBUS_GW),
        "bacnet": bacnet_info(True, BACNET_SIM_ADDRESS),
        "can": dict(can_transport),
    }


def configure_virtual_can(adapter, channel):
    """Route one production CANAdapter instance over a python-can virtual bus.

    This changes only the demo process transport.  Endpoint resolution,
    encoding, decoding and send/receive code in the production adapter are
    untouched.
    """

    def connect_virtual(connection_name):
        if connection_name not in adapter.connections:
            raise KeyError(
                f"Unknown CAN connection: {connection_name}"
            )

        with adapter.locks[connection_name]:
            if adapter.connected[connection_name]:
                return True

            bus = can.Bus(interface="virtual", channel=channel)
            adapter.buses[connection_name] = bus
            adapter.connected[connection_name] = True
            return True

    adapter._connect_one = connect_virtual


def _wait_for(path, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if os.path.exists(path):
            return True
        time.sleep(0.05)
    return False


def _clean_links():
    for path in (MODBUS_SIM, MODBUS_GW):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def _stop_process(process, timeout=5.0):
    if process is None:
        return

    if process.poll() is None:
        try:
            process.terminate()
            process.wait(timeout=timeout)
        except Exception:
            try:
                process.kill()
                process.wait(timeout=timeout)
            except Exception:
                pass


class DemoEnvironment:
    """Own the simulators and independent peers for one demo session."""

    def __init__(self, config, can_transport):
        self.config = config
        self.can_transport = can_transport
        self.config_path = TMP / "demo_config.yaml"

        self.gateway = None
        self.socat = None
        self.slave = None
        self.sim = None
        self.client = None
        self.peer_adapter = None

        self._reader_stop = threading.Event()
        self._reader_thread = None
        self._frames = {}
        self._frames_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Startup / shutdown
    # ------------------------------------------------------------------

    def start(self):
        TMP.mkdir(parents=True, exist_ok=True)
        _clean_links()

        self.socat = subprocess.Popen(
            [
                "socat",
                "-d",
                "-d",
                "pty,raw,echo=0,link=" + MODBUS_SIM,
                "pty,raw,echo=0,link=" + MODBUS_GW,
            ],
            cwd=str(ROOT),
            stdout=open(TMP / "socat.log", "ab", buffering=0),
            stderr=subprocess.STDOUT,
        )

        if not _wait_for(MODBUS_SIM) or not _wait_for(MODBUS_GW):
            _stop_process(self.socat)
            self.socat = None
            raise RuntimeError("socat did not create both Modbus PTY links")

        self.slave = ControlledModbusSlave(MODBUS_SIM)
        self.slave.start()

        self.sim = ControlledBACnetSimulator(BACNET_SIM_ADDRESS, 1001)
        self.sim.start()

        self.client = IndependentBACnetClient()

        self.peer_adapter = CANAdapter(self.config)
        if self.can_transport["mode"] == "virtual":
            configure_virtual_can(
                self.peer_adapter,
                self.can_transport["channel"],
            )

        if not self.peer_adapter.connect("can_bus"):
            raise RuntimeError("independent CAN peer failed to connect")

        self._start_can_reader()

        # Deterministic initial source values.  These are simulator seeds; the
        # Gateway observes them over the real protocol transports.
        self.sim.set_ai(1, 25.5)
        self.sim.set_ai(2, 12.75)
        self.slave.bank.set_holding(1, 1234)
        self.slave.bank.set_holding(2, 2534)
        self.slave.bank.set_holding(5, 500)

        self.config_path.write_text(
            yaml.safe_dump(self.config, sort_keys=False),
            encoding="utf-8",
        )

        return str(self.config_path)

    def configure_gateway(self, gateway):
        self.gateway = gateway

        if self.can_transport["mode"] == "virtual":
            configure_virtual_can(
                gateway.adapters["can"],
                self.can_transport["channel"],
            )

    def after_engine_start(self):
        """Seed event-driven CAN sources once the gateway receiver is ready."""

        r5_destination = self.config["routes"][
            "r5_bidirectional_modbus_can"
        ]["destination"]
        r3_source = self.config["routes"][
            "r3_can_speed_to_bacnet"
        ]["source"]

        for _ in range(5):
            self.peer_adapter.write(r5_destination, 500)
            time.sleep(0.1)

        for _ in range(3):
            self.peer_adapter.write(r3_source, 900)
            time.sleep(0.1)

        # The bidirectional route only forwards after both baselines exist.
        # Wait for the engine to observe the Modbus source, then change it
        # through the real Modbus transport so R5 performs a real transfer
        # instead of sitting at its baseline.
        if self._wait_last_value(
            "r5_bidirectional_modbus_can",
            "source",
            timeout=3.0,
        ):
            source = self.config["routes"][
                "r5_bidirectional_modbus_can"
            ]["source"]
            self.gateway.adapters["modbus_rtu"].write(source, 505)

    def _wait_last_value(self, route_id, side, timeout):
        engine = self.gateway.engine
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            with engine.state_lock:
                if (route_id, side) in engine.last_values:
                    return True
            time.sleep(0.05)

        return False

    def stop(self):
        self._reader_stop.set()

        if self._reader_thread is not None:
            self._reader_thread.join(timeout=3)
            self._reader_thread = None

        if self.peer_adapter is not None:
            try:
                self.peer_adapter.close()
            except Exception:
                logger.exception("Error closing demo CAN peer")
            self.peer_adapter = None

        if self.client is not None:
            try:
                self.client.close()
            except Exception:
                logger.exception("Error closing independent BACnet client")
            self.client = None

        if self.sim is not None:
            try:
                self.sim.close()
            except Exception:
                logger.exception("Error closing BACnet simulator")
            self.sim = None

        if self.slave is not None:
            try:
                self.slave.stop()
            except Exception:
                logger.exception("Error stopping Modbus slave")
            self.slave = None

        _stop_process(self.socat)
        self.socat = None
        _clean_links()

        self.gateway = None

    # ------------------------------------------------------------------
    # CAN peer
    # ------------------------------------------------------------------

    def _start_can_reader(self):
        self._reader_stop.clear()
        self._reader_thread = threading.Thread(
            target=self._can_reader,
            name="hmi-can-peer-reader",
            daemon=True,
        )
        self._reader_thread.start()

    def _can_reader(self):
        while not self._reader_stop.is_set():
            try:
                message = self.peer_adapter.receive_frame(
                    "can_bus",
                    timeout=0.1,
                )
            except Exception:
                if self._reader_stop.is_set():
                    break
                logger.exception("Independent CAN peer receive failed")
                time.sleep(0.2)
                continue

            if message is None:
                continue

            from hmi.service.events import utc_timestamp

            key = (message.arbitration_id, message.is_extended_id)
            with self._frames_lock:
                self._frames[key] = (message, utc_timestamp())

    def _latest_frame(self, endpoint):
        frame_format = endpoint.get("frame_format", "standard")
        key = (
            int(endpoint.get("can_id")),
            frame_format == "extended",
        )

        with self._frames_lock:
            return self._frames.get(key)

    # ------------------------------------------------------------------
    # Source injection / destination readback
    # ------------------------------------------------------------------

    def _control(self, definition, side):
        for control in definition.get("controls", []):
            if control["side"] == side:
                return control
        raise ValueError(
            f"No source control for {definition['name']} {side}"
        )

    def inject(self, definition, side, value):
        if self.gateway is None:
            raise RuntimeError("Gateway is not running")

        control = self._control(definition, side)
        endpoint = definition[side]["endpoint"]
        kind = control["kind"]

        if kind == "modbus_write":
            self.gateway.adapters["modbus_rtu"].write(endpoint, value)
            return

        if kind == "simulator_analog_input":
            self.sim.set_ai(control["instance"], value)
            return

        if kind == "bacnet_write":
            self.client.write(
                f"analogValue,{control['instance']}",
                value,
            )
            return

        if kind == "can_frame":
            self.peer_adapter.write(endpoint, value)
            return

        raise ValueError(f"Unsupported source control kind: {kind}")

    def readback(self, definition, side, gateway):
        """Read the destination independently, using real transports.

        Returns a dict with value/timestamp/source/independent_raw.  Raises on
        transport failure; the caller records the failure honestly.
        """

        from hmi.service.events import utc_timestamp

        endpoint = definition[side]["endpoint"]
        protocol = definition[side]["protocol"]

        if protocol == "modbus_rtu":
            value = gateway.adapters["modbus_rtu"].read(endpoint)
            raw = None

            if (
                self.slave is not None
                and endpoint.get("register_type") == "holding_register"
            ):
                raw = self.slave.bank.get_holding(
                    int(endpoint.get("address"))
                )

            return {
                "value": value,
                "timestamp": utc_timestamp(),
                "source": (
                    "production Modbus read (separate transaction) "
                    "+ controlled slave bank"
                ),
                "independent_raw": raw,
                "independent": True,
            }

        if protocol == "bacnet_ip":
            object_id = (
                f"{endpoint['object_type']},"
                f"{endpoint['object_instance']}"
            )
            value = float(self.client.read(object_id))

            return {
                "value": value,
                "timestamp": utc_timestamp(),
                "source": "independent BACnet client",
                "independent_raw": value,
                "independent": True,
            }

        if protocol == "can":
            item = self._latest_frame(endpoint)

            if item is None:
                return {
                    "value": None,
                    "timestamp": utc_timestamp(),
                    "source": "independent CAN peer",
                    "independent_raw": None,
                    "independent": True,
                    "error": "no CAN frame received yet",
                }

            message, received_at = item
            value = self.peer_adapter.decode_frame(endpoint, message)

            return {
                "value": value,
                "timestamp": received_at,
                "source": "independent CAN peer + production CAN decode",
                "independent_raw": message.data.hex(),
                "independent": True,
            }

        raise ValueError(f"Unsupported readback protocol: {protocol}")

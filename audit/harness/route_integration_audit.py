#!/usr/bin/env python3
"""End-to-end cross-protocol route audit using real protocol transports.

Starts a real Modbus RTU slave over socat PTYs, a real BACnet/IP simulator, and
uses Linux SocketCAN on vcan0 as an independent CAN peer.  The production
Gateway/RouteEngine/adapters are used unchanged.  Every destination is checked
outside the gateway's own write-verification path.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "audit" / "harness"))

import can  # noqa: E402
import yaml  # noqa: E402

from adapters.modbus_adapter import ModbusAdapter  # noqa: E402
from gateway import Gateway  # noqa: E402
from bacnet_audit import IndependentBACnetClient  # noqa: E402
from controlled_bacnet_sim import ControlledBACnetSimulator  # noqa: E402
from controlled_modbus_slave import ControlledModbusSlave  # noqa: E402

EVIDENCE = ROOT / "audit" / "evidence"
LOG_DIR = EVIDENCE / "route_logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
TMP = Path("/tmp/gateway-audit")
TMP.mkdir(parents=True, exist_ok=True)

MODBUS_SIM = "/tmp/modbus-sim"
MODBUS_GW = "/tmp/modbus-gateway"
CAN_INTERFACE = os.environ.get("CAN_INTERFACE", "vcan0")
CAN_TRANSPORT_REQUESTED = os.environ.get("CAN_TRANSPORT", "auto")
VIRTUAL_CAN_CHANNEL = "gateway-audit-virtual"
CAN_MODE = None
CAN_CHANNEL = None
BACNET_SIM_ADDRESS = "127.0.0.1/8:47808"
BACNET_GW_ADDRESS = "127.0.0.1/8:47809"
BACNET_CLIENT_ADDRESS = "127.0.0.1/8:47810"

RESULTS: list[dict] = []


def record(name: str, status: str, detail: str = "") -> None:
    RESULTS.append({"test": name, "status": status, "detail": detail})
    print(f"[{status}] {name}" + (f" -- {detail}" if detail else ""), flush=True)


def wait_for(path: str, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if os.path.exists(path):
            return True
        time.sleep(0.05)
    return False


def wait_until(predicate, timeout: float = 10.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = predicate()
            if last:
                return last
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(interval)
    return last


def select_can_transport() -> tuple[str, str]:
    """Choose SocketCAN when available, otherwise python-can virtual."""

    if CAN_TRANSPORT_REQUESTED == "virtual":
        return "virtual", VIRTUAL_CAN_CHANNEL

    if CAN_TRANSPORT_REQUESTED not in ("auto", "socketcan"):
        raise ValueError(
            "CAN_TRANSPORT must be auto, socketcan, or virtual"
        )

    try:
        probe = can.Bus(interface="socketcan", channel=CAN_INTERFACE)
        probe.shutdown()
        return "socketcan", CAN_INTERFACE

    except Exception:
        if CAN_TRANSPORT_REQUESTED == "socketcan":
            raise
        return "virtual", VIRTUAL_CAN_CHANNEL


def can_transport_label() -> str:
    if CAN_MODE == "socketcan":
        return f"SocketCAN/{CAN_CHANNEL} (real vcan integration)"
    return (
        f"python-can virtual/{CAN_CHANNEL} "
        "(fallback; SocketCAN/vcan NOT tested)"
    )


def configure_virtual_can_adapter(gateway) -> None:
    """Route the production CAN adapter over a python-can virtual bus.

    This changes only the test process transport.  The production adapter's
    endpoint resolution, encode, and send code are unchanged.
    """

    if CAN_MODE != "virtual":
        return

    adapter = gateway.adapters["can"]

    def connect_virtual(connection_name):
        if connection_name not in adapter.connections:
            raise KeyError(
                f"Unknown CAN connection: {connection_name}"
            )

        with adapter.locks[connection_name]:
            if adapter.connected[connection_name]:
                return True

            bus = can.Bus(
                interface="virtual",
                channel=CAN_CHANNEL,
            )

            adapter.buses[connection_name] = bus
            adapter.connected[connection_name] = True
            return True

    adapter._connect_one = connect_virtual


def clean_links() -> None:
    for path in (MODBUS_SIM, MODBUS_GW):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def start_socat() -> subprocess.Popen:
    clean_links()
    log = open(LOG_DIR / "socat.log", "ab", buffering=0)
    proc = subprocess.Popen(
        [
            "socat",
            "-d",
            "-d",
            "pty,raw,echo=0,link=" + MODBUS_SIM,
            "pty,raw,echo=0,link=" + MODBUS_GW,
        ],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    if not wait_for(MODBUS_SIM) or not wait_for(MODBUS_GW):
        raise RuntimeError("socat did not create both PTY links")
    return proc


def stop(proc: subprocess.Popen | None, sig=signal.SIGTERM) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            proc.send_signal(sig)
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
            proc.wait(timeout=5)


def endpoint_modbus(device, address, datatype="uint16", register_type="holding_register", scale=1, offset=0):
    return {
        "device": device,
        "register_type": register_type,
        "address": address,
        "datatype": datatype,
        "scale": scale,
        "offset": offset,
    }


def endpoint_bacnet(device, object_type, instance, datatype="real", scale=1, offset=0):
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


def safe_bacnet_read(client, object_id):
    try:
        return float(client.read(object_id))
    except Exception:
        return None


def wait_can_value(peer, can_id, expected, timeout=8.0):
    """Wait for a CAN frame whose first bytes match expected."""

    def check():
        message = recv_can(peer, can_id, timeout=0.1)
        if message is None:
            return None
        if message.data[: len(expected)] != expected:
            return None
        return message

    return wait_until(check, timeout=timeout)


def make_config():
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
                "interface": CAN_CHANNEL or CAN_INTERFACE,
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
                "remote_address": "127.0.0.1:47808",
            },
        },
        "routes": {
            "r1_bacnet_temp_to_modbus": {
                "direction": "one_way",
                "source": endpoint_bacnet("building_controller", "analog-input", 1),
                "destination": endpoint_modbus("plc", 3, scale=100),
            },
            "r2_modbus_pressure_to_can": {
                "direction": "one_way",
                "source": endpoint_modbus("plc", 1),
                "destination": endpoint_can("motor_controller", 0x101),
            },
            "r3_can_speed_to_bacnet": {
                "direction": "one_way",
                "source": endpoint_can("motor_controller", 0x102),
                "destination": endpoint_bacnet("building_controller", "analog-value", 2),
            },
            "r4_bacnet_setpoint_to_modbus": {
                "direction": "one_way",
                "source": endpoint_bacnet("building_controller", "analog-value", 1),
                "destination": endpoint_modbus("plc", 4, scale=10),
            },
            "r5_bidirectional_modbus_can": {
                "direction": "bidirectional",
                "conflict_policy": "last_received_wins",
                "source": endpoint_modbus("plc", 5),
                "destination": endpoint_can("motor_controller", 0x200),
            },
            "r6_modbus_to_bacnet": {
                "direction": "one_way",
                "source": endpoint_modbus("plc", 2, scale=100),
                "destination": endpoint_bacnet(
                    "building_controller",
                    "analog-value",
                    3,
                ),
            },
            "r7_bacnet_to_can": {
                "direction": "one_way",
                "source": endpoint_bacnet(
                    "building_controller",
                    "analog-input",
                    2,
                ),
                "destination": endpoint_can(
                    "motor_controller",
                    0x103,
                    signal_scale=100,
                ),
            },
        },
        "logging": {
            "level": "INFO",
            "file": "/tmp/gateway-audit/route-gateway.log",
            "max_bytes": 5242880,
            "backup_count": 3,
        },
        "monitoring": {
            "health_check_interval_ms": 1000,
            "stale_after_ms": 3000,
            "reconnect_interval_ms": 5000,
        },
    }


CAN_RX_BUFFER: list = []


def recv_can(peer: can.Bus, can_id: int, timeout: float = 0.3):
    for index, msg in enumerate(CAN_RX_BUFFER):
        if msg.arbitration_id == can_id:
            return CAN_RX_BUFFER.pop(index)

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = peer.recv(timeout=max(0.01, deadline - time.monotonic()))
        if msg is None:
            continue
        if msg.arbitration_id == can_id:
            return msg
        CAN_RX_BUFFER.append(msg)
        if len(CAN_RX_BUFFER) > 1000:
            CAN_RX_BUFFER.pop(0)
    return None


def drain_can(peer: can.Bus) -> None:
    CAN_RX_BUFFER.clear()
    while peer.recv(timeout=0.02) is not None:
        pass


def can_u16(value: int) -> bytes:
    """Encode a uint16 signal at offset 0, padded to an 8-byte CAN payload."""
    return int(value).to_bytes(2, "big") + bytes(6)


def main() -> int:
    global CAN_MODE, CAN_CHANNEL

    socat = slave = sim = gateway = client = peer = None
    config_path = TMP / "route_config.yaml"
    try:
        CAN_MODE, CAN_CHANNEL = select_can_transport()
        record("CAN transport selected", "PASS", can_transport_label())

        config = make_config()
        config_path.write_text(yaml.safe_dump(config, sort_keys=False))
        record("temporary route config written", "PASS", str(config_path))

        socat = start_socat()
        record("socat PTY pair created", "PASS", f"{MODBUS_SIM} <-> {MODBUS_GW}")

        slave = ControlledModbusSlave(MODBUS_SIM)
        slave.start()
        record("controlled Modbus RTU slave started", "PASS", MODBUS_SIM)

        sim = ControlledBACnetSimulator(BACNET_SIM_ADDRESS, 1001)
        sim.start()
        record("controlled BACnet/IP simulator started", "PASS", BACNET_SIM_ADDRESS)

        client = IndependentBACnetClient()
        record("independent BACnet client started", "PASS", BACNET_CLIENT_ADDRESS)

        peer = can.Bus(interface=CAN_MODE, channel=CAN_CHANNEL)
        drain_can(peer)
        record("independent CAN peer opened", "PASS", can_transport_label())

        # Set deterministic sources before startup.
        sim.set_ai(1, 25.5)
        sim.set_ai(2, 12.75)
        slave.bank.set_holding(1, 1234)
        slave.bank.set_holding(2, 2534)
        sim.set_av(1, 22.5)
        slave.bank.set_holding(5, 500)
        peer.send(can.Message(arbitration_id=0x200, data=can_u16(500), is_extended_id=False))
        record(
            "source values prepared",
            "PASS",
            "AI1=25.5, AI2=12.75, HR1=1234, HR2=2534, "
            "AV1=22.5, HR5=500, CAN 0x200=500",
        )

        # Independent confirmation of source values.
        ai1_source = safe_bacnet_read(client, "analogInput,1")
        av1_source = safe_bacnet_read(client, "analogValue,1")
        ai2_source = safe_bacnet_read(client, "analogInput,2")
        record(
            "independent read BACnet AI1",
            "PASS" if ai1_source is not None and abs(ai1_source - 25.5) < 1e-5 else "FAIL",
            f"value={ai1_source}",
        )
        record(
            "independent read BACnet AV1",
            "PASS" if av1_source is not None and abs(av1_source - 22.5) < 1e-5 else "FAIL",
            f"value={av1_source}",
        )
        record(
            "independent read BACnet AI2",
            "PASS" if ai2_source is not None and abs(ai2_source - 12.75) < 1e-5 else "FAIL",
            f"value={ai2_source}",
        )

        gateway = Gateway(str(config_path))
        configure_virtual_can_adapter(gateway)
        started = gateway.engine.start()
        record("production Gateway/RouteEngine started", "PASS" if started else "FAIL", f"started={started}")
        if not started:
            raise RuntimeError("route engine did not start any workers")

        # Make sure the bidirectional destination side sees its 500 baseline
        # after its worker is listening.  Frames sent before startup are not
        # queued for the gateway's newly created SocketCAN socket.
        for _ in range(5):
            peer.send(
                can.Message(
                    arbitration_id=0x200,
                    data=can_u16(500),
                    is_extended_id=False,
                )
            )
            time.sleep(0.1)
        record("R5 CAN destination baseline sent", "PASS", "0x200=500")

        # R1: BACnet AI1 -> Modbus HR3 (25.5 -> raw 2550).
        ok = wait_until(lambda: slave.bank.get_holding(3) == 2550, timeout=10)
        record(
            "R1 BACnet AI1 -> Modbus HR3 initial",
            "PASS" if ok else "FAIL",
            f"HR3 raw={slave.bank.get_holding(3)} expected=2550",
        )

        # R2: Modbus HR1 -> CAN 0x101 (1234 -> 0x04D2).
        msg = wait_until(lambda: recv_can(peer, 0x101, timeout=0.1), timeout=8)
        record(
            "R2 Modbus HR1 -> CAN 0x101 initial",
            "PASS" if msg is not None and msg.data[:2] == b"\x04\xD2" else "FAIL",
            f"frame={None if msg is None else msg.data.hex()} expected=04d2000000000000",
        )

        # R4: BACnet AV1 -> Modbus HR4 (22.5 -> raw 225).
        ok = wait_until(lambda: slave.bank.get_holding(4) == 225, timeout=10)
        record(
            "R4 BACnet AV1 -> Modbus HR4 initial",
            "PASS" if ok else "FAIL",
            f"HR4 raw={slave.bank.get_holding(4)} expected=225",
        )

        # R3: CAN 0x102 -> BACnet AV2 (900.0).
        deadline = time.monotonic() + 10
        av2 = None
        while time.monotonic() < deadline:
            peer.send(can.Message(arbitration_id=0x102, data=can_u16(900), is_extended_id=False))
            time.sleep(0.1)
            try:
                av2 = float(client.read("analogValue,2"))
            except Exception:
                av2 = None
            if av2 is not None and abs(av2 - 900.0) < 1e-5:
                break
        record(
            "R3 CAN 0x102 -> BACnet AV2 initial",
            "PASS" if av2 is not None and abs(av2 - 900.0) < 1e-5 else "FAIL",
            f"AV2={av2} expected=900.0",
        )

        # R6: Modbus HR2 (2534, source scale 100) -> BACnet AV3 (25.34).
        def av3_matches(expected):
            value = safe_bacnet_read(client, "analogValue,3")
            return value is not None and abs(value - expected) < 1e-4

        ok = wait_until(lambda: av3_matches(25.34), timeout=10)
        av3 = safe_bacnet_read(client, "analogValue,3")
        record(
            "R6 Modbus HR2 -> BACnet AV3 initial",
            "PASS" if ok else "FAIL",
            f"HR2 raw=2534 AV3={av3} expected=25.34",
        )

        # R7: BACnet AI2 (12.75) -> CAN 0x103 (1275 at signal scale 100).
        r7_initial_frame = wait_can_value(
            peer,
            0x103,
            (1275).to_bytes(2, "big"),
            timeout=8,
        )
        record(
            "R7 BACnet AI2 -> CAN 0x103 initial",
            "PASS" if r7_initial_frame is not None else "FAIL",
            "AI2=12.75 "
            f"frame={None if r7_initial_frame is None else r7_initial_frame.data.hex()} "
            "expected=04fb000000000000",
        )

        # Change every source and verify each destination again.
        sim.set_ai(1, 30.25)
        ok = wait_until(lambda: slave.bank.get_holding(3) == 3025, timeout=10)
        record(
            "R1 changed source BACnet AI1 -> Modbus HR3",
            "PASS" if ok else "FAIL",
            f"AI1=30.25 HR3 raw={slave.bank.get_holding(3)} expected=3025",
        )

        slave.bank.set_holding(1, 4321)
        r2_changed_msg = wait_until(lambda: recv_can(peer, 0x101, timeout=0.1), timeout=8)
        record(
            "R2 changed source Modbus HR1 -> CAN 0x101",
            "PASS" if r2_changed_msg is not None and r2_changed_msg.data[:2] == b"\x10\xE1" else "FAIL",
            f"HR1=4321 frame={None if r2_changed_msg is None else r2_changed_msg.data.hex()} expected=10e1000000000000",
        )

        sim.set_av(1, 26.7)
        ok = wait_until(lambda: slave.bank.get_holding(4) == 267, timeout=10)
        record(
            "R4 changed source BACnet AV1 -> Modbus HR4",
            "PASS" if ok else "FAIL",
            f"AV1=26.7 HR4 raw={slave.bank.get_holding(4)} expected=267",
        )

        deadline = time.monotonic() + 10
        av2 = None
        while time.monotonic() < deadline:
            peer.send(can.Message(arbitration_id=0x102, data=can_u16(1200), is_extended_id=False))
            time.sleep(0.1)
            try:
                av2 = float(client.read("analogValue,2"))
            except Exception:
                av2 = None
            if av2 is not None and abs(av2 - 1200.0) < 1e-5:
                break
        record(
            "R3 changed source CAN 0x102 -> BACnet AV2",
            "PASS" if av2 is not None and abs(av2 - 1200.0) < 1e-5 else "FAIL",
            f"AV2={av2} expected=1200.0",
        )

        slave.bank.set_holding(2, 6789)
        ok = wait_until(lambda: av3_matches(67.89), timeout=10)
        av3 = safe_bacnet_read(client, "analogValue,3")
        record(
            "R6 changed source Modbus HR2 -> BACnet AV3",
            "PASS" if ok else "FAIL",
            f"HR2 raw=6789 AV3={av3} expected=67.89",
        )

        sim.set_ai(2, 14.25)
        r7_changed_frame = wait_can_value(
            peer,
            0x103,
            (1425).to_bytes(2, "big"),
            timeout=8,
        )
        record(
            "R7 changed source BACnet AI2 -> CAN 0x103",
            "PASS" if r7_changed_frame is not None else "FAIL",
            "AI2=14.25 "
            f"frame={None if r7_changed_frame is None else r7_changed_frame.data.hex()} "
            "expected=0591000000000000",
        )

        # Bidirectional route R5: establish baseline, change Modbus source,
        # then send a genuine CAN-origin change.
        time.sleep(0.5)
        drain_can(peer)
        slave.bank.set_holding(5, 700)
        can_700 = wait_until(lambda: recv_can(peer, 0x200, timeout=0.1), timeout=8)
        record(
            "R5 bidirectional Modbus HR5 -> CAN 0x200",
            "PASS" if can_700 is not None and can_700.data[:2] == (700).to_bytes(2, "big") else "FAIL",
            f"HR5=700 frame={None if can_700 is None else can_700.data.hex()}",
        )
        peer.send(can.Message(arbitration_id=0x200, data=can_u16(800), is_extended_id=False))
        ok = wait_until(lambda: slave.bank.get_holding(5) == 800, timeout=8)
        record(
            "R5 bidirectional CAN 0x200 -> Modbus HR5",
            "PASS" if ok else "FAIL",
            f"CAN=800 HR5 raw={slave.bank.get_holding(5)} expected=800",
        )
        time.sleep(1.0)
        record(
            "R5 echo stability (no oscillation)",
            "PASS" if slave.bank.get_holding(5) == 800 else "FAIL",
            f"HR5 raw={slave.bank.get_holding(5)} after 1s expected=800",
        )

        # Independently read the Modbus source and destinations using a fresh
        # adapter after the gateway has stopped.
        gateway.stop()
        gateway = None
        time.sleep(0.5)
        verifier = ModbusAdapter(config)
        modbus_reads = {}
        try:
            verifier_ok = verifier.connect("modbus_bus")
            record("independent Modbus verifier connected", "PASS" if verifier_ok else "FAIL", f"connected={verifier_ok}")
            for address, expected, label in (
                (3, 3025, "R1 destination HR3"),
                (4, 267, "R4 destination HR4"),
                (1, 4321, "R2 source HR1"),
                (2, 6789, "R6 source HR2"),
                (5, 800, "R5 CAN->Modbus destination HR5"),
            ):
                raw = verifier.read(endpoint_modbus("plc", address))
                modbus_reads[address] = raw
                record(
                    f"independent Modbus read {label}",
                    "PASS" if raw == expected else "FAIL",
                    f"address={address} value={raw} expected={expected}",
                )
        finally:
            verifier.close()

        # Independent BACnet destination read after gateway shutdown.
        av2 = float(client.read("analogValue,2"))
        record(
            "independent BACnet read R3 destination AV2",
            "PASS" if abs(av2 - 1200.0) < 1e-5 else "FAIL",
            f"AV2={av2} expected=1200.0",
        )
        av3 = safe_bacnet_read(client, "analogValue,3")
        record(
            "independent BACnet read R6 destination AV3",
            "PASS" if av3 is not None and abs(av3 - 67.89) < 1e-4 else "FAIL",
            f"AV3={av3} expected=67.89",
        )
        ai2 = safe_bacnet_read(client, "analogInput,2")
        record(
            "independent BACnet read R7 source AI2",
            "PASS" if ai2 is not None and abs(ai2 - 14.25) < 1e-5 else "FAIL",
            f"AI2={ai2} expected=14.25",
        )

        # Six directed protocol combinations, using the independently observed
        # destination values above and the CAN frames captured by the
        # independent CAN peer.
        r2_frame = None if r2_changed_msg is None else r2_changed_msg.data.hex()
        r7_frame = None if r7_changed_frame is None else r7_changed_frame.data.hex()
        r5_frame = None if can_700 is None else can_700.data.hex()

        matrix = [
            {
                "combination": "BACnet -> Modbus",
                "route": "R1",
                "source": "BACnet AI1 = 30.25",
                "conversion": "real -> uint16, destination scale 100",
                "expected": "HR3 raw = 3025",
                "actual": f"HR3 raw = {modbus_reads.get(3)}",
                "status": "PASS" if modbus_reads.get(3) == 3025 else "FAIL",
            },
            {
                "combination": "Modbus -> BACnet",
                "route": "R6",
                "source": "Modbus HR2 raw = 6789 (source scale 100) -> 67.89",
                "conversion": "source scale 100; real destination",
                "expected": "AV3 = 67.89",
                "actual": f"AV3 = {av3}",
                "status": "PASS" if av3 is not None and abs(av3 - 67.89) < 1e-4 else "FAIL",
            },
            {
                "combination": "Modbus -> CAN",
                "route": "R2",
                "source": "Modbus HR1 = 4321",
                "conversion": "uint16, scale 1",
                "expected": "CAN 0x101 first two bytes = 10e1",
                "actual": f"CAN 0x101 frame = {r2_frame}",
                "status": "PASS" if r2_frame is not None and r2_frame.startswith("10e1") else "FAIL",
            },
            {
                "combination": "CAN -> Modbus",
                "route": "R5",
                "source": "CAN 0x200 = 800",
                "conversion": "uint16, scale 1 (bidirectional)",
                "expected": "HR5 raw = 800",
                "actual": f"HR5 raw = {modbus_reads.get(5)}",
                "status": "PASS" if modbus_reads.get(5) == 800 else "FAIL",
            },
            {
                "combination": "CAN -> BACnet",
                "route": "R3",
                "source": "CAN 0x102 = 1200",
                "conversion": "uint16 -> real, scale 1",
                "expected": "AV2 = 1200.0",
                "actual": f"AV2 = {av2}",
                "status": "PASS" if abs(av2 - 1200.0) < 1e-5 else "FAIL",
            },
            {
                "combination": "BACnet -> CAN",
                "route": "R7",
                "source": "BACnet AI2 = 14.25",
                "conversion": "real -> uint16, destination signal scale 100",
                "expected": "CAN 0x103 first two bytes = 0591 (1425)",
                "actual": f"CAN 0x103 frame = {r7_frame}",
                "status": "PASS" if r7_frame is not None and r7_frame.startswith("0591") else "FAIL",
            },
        ]

        print("\nSIX-ROUTE LIVE VALUE-CHANGE DEMO")
        for row in matrix:
            print(
                f"\n{row['route']}  {row['combination']}  {row['status']}"
            )
            print(f"  Source:               {row['source']}")
            print(f"  Conversion:           {row['conversion']}")
            print(f"  Expected destination: {row['expected']}")
            print(f"  Actual readback:      {row['actual']}")
        print(f"\nCAN transport: {can_transport_label()}")

        matrix_status = (
            "PASS" if all(row["status"] == "PASS" for row in matrix) else "FAIL"
        )
        record(
            "six-route directed matrix",
            matrix_status,
            f"{sum(1 for row in matrix if row['status'] == 'PASS')}/6 PASS; "
            f"CAN transport: {can_transport_label()}",
        )
        (EVIDENCE / "11_routes_matrix.json").write_text(
            json.dumps(
                {
                    "can_transport": can_transport_label(),
                    "socketcan_tested": CAN_MODE == "socketcan",
                    "rows": matrix,
                },
                indent=2,
            )
            + "\n"
        )

        # BACnet source values must still be independently visible.
        ai1 = float(client.read("analogInput,1"))
        av1 = float(client.read("analogValue,1"))
        record(
            "independent BACnet source reads",
            "PASS" if abs(ai1 - 30.25) < 1e-5 and abs(av1 - 26.7) < 1e-5 else "FAIL",
            f"AI1={ai1} expected=30.25; AV1={av1} expected=26.7",
        )

        record("gateway shutdown", "PASS", "engine stopped and adapters closed")

    except Exception as exc:  # noqa: BLE001
        record("harness aborted", "FAIL", f"{type(exc).__name__}: {exc}")
        traceback.print_exc()
    finally:
        if gateway is not None:
            try:
                gateway.stop()
            except Exception:
                pass
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        if sim is not None:
            try:
                sim.close()
            except Exception:
                pass
        if peer is not None:
            try:
                peer.shutdown()
            except Exception:
                pass
        if slave is not None:
            try:
                slave.stop()
            except Exception:
                pass
        stop(socat)
        clean_links()

    passed = sum(1 for r in RESULTS if r["status"] == "PASS")
    failed = sum(1 for r in RESULTS if r["status"] == "FAIL")
    print(f"\nSUMMARY: {passed} passed, {failed} failed, {len(RESULTS)} total")
    (EVIDENCE / "11_routes_results.json").write_text(json.dumps(RESULTS, indent=2) + "\n")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

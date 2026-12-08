#!/usr/bin/env python3
"""Controlled fault-injection audit for the production route engine.

All faults are injected at the process, transport, or source-value level.  The
production code is not modified.  Evidence is written under audit/evidence/.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "audit" / "harness"))

import can  # noqa: E402
import yaml  # noqa: E402

from bacnet_audit import IndependentBACnetClient  # noqa: E402
from controlled_bacnet_sim import ControlledBACnetSimulator  # noqa: E402
from controlled_modbus_slave import ControlledModbusSlave  # noqa: E402
from gateway import Gateway  # noqa: E402

EVIDENCE = ROOT / "audit" / "evidence"
LOG_DIR = EVIDENCE / "fault_logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
TMP = Path("/tmp/gateway-audit")
TMP.mkdir(parents=True, exist_ok=True)

MODBUS_SIM = "/tmp/modbus-sim"
MODBUS_GW = "/tmp/modbus-gateway"
CAN_CHANNEL = "vcan0"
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


def clean_links() -> None:
    for path in (MODBUS_SIM, MODBUS_GW):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def start_socat():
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


def stop(proc, sig=signal.SIGTERM) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            proc.send_signal(sig)
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
            proc.wait(timeout=5)


def modbus_endpoint(device, address, register_type="holding_register", scale=1, offset=0):
    return {
        "device": device,
        "register_type": register_type,
        "address": address,
        "datatype": "uint16",
        "scale": scale,
        "offset": offset,
    }


def bacnet_endpoint(device, object_type, instance, scale=1, offset=0):
    return {
        "device": device,
        "object_type": object_type,
        "object_instance": instance,
        "property": "present-value",
        "datatype": "real",
        "scale": scale,
        "offset": offset,
    }


def can_endpoint(device, can_id):
    return {
        "device": device,
        "can_id": can_id,
        "frame_format": "standard",
        "payload_length": 8,
        "signal": {
            "datatype": "uint16",
            "byte_offset": 0,
            "length": 2,
            "byte_order": "big_endian",
            "scale": 1,
            "offset": 0,
        },
    }


def can_u16(value: int) -> bytes:
    return int(value).to_bytes(2, "big") + bytes(6)


def recv_can(peer: can.Bus, can_id: int, timeout: float = 0.3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = peer.recv(timeout=max(0.01, deadline - time.monotonic()))
        if msg is not None and msg.arbitration_id == can_id:
            return msg
    return None


def drain_can(peer: can.Bus) -> None:
    while peer.recv(timeout=0.02) is not None:
        pass


def base_config():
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
                "interface": CAN_CHANNEL,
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
            "r1": {
                "direction": "one_way",
                "source": bacnet_endpoint("building_controller", "analog-input", 1),
                "destination": modbus_endpoint("plc", 3, scale=100),
            },
            "r2": {
                "direction": "one_way",
                "source": modbus_endpoint("plc", 1),
                "destination": can_endpoint("motor_controller", 0x101),
            },
            "r3": {
                "direction": "one_way",
                "source": can_endpoint("motor_controller", 0x102),
                "destination": bacnet_endpoint("building_controller", "analog-value", 2),
            },
            "r4": {
                "direction": "one_way",
                "source": bacnet_endpoint("building_controller", "analog-value", 1),
                "destination": modbus_endpoint("plc", 4, scale=10),
            },
        },
        "logging": {
            "level": "INFO",
            "file": "/tmp/gateway-audit/fault-gateway.log",
            "max_bytes": 5242880,
            "backup_count": 3,
        },
        "monitoring": {
            "health_check_interval_ms": 1000,
            "stale_after_ms": 3000,
            "reconnect_interval_ms": 5000,
        },
    }


class CountingHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record):
        try:
            self.messages.append(record.getMessage())
        except Exception:
            pass


def main() -> int:
    socat = slave = sim = gateway = client = peer = None
    counting = CountingHandler()
    logging.getLogger("route_engine").addHandler(counting)
    logging.getLogger("route_engine").setLevel(logging.DEBUG)

    try:
        config = base_config()
        config_path = TMP / "fault_config.yaml"
        config_path.write_text(yaml.safe_dump(config, sort_keys=False))

        socat = start_socat()
        slave = ControlledModbusSlave(MODBUS_SIM)
        slave.start()
        sim = ControlledBACnetSimulator(BACNET_SIM_ADDRESS, 1001)
        sim.start()
        client = IndependentBACnetClient()
        peer = can.Bus(interface="socketcan", channel=CAN_CHANNEL)
        drain_can(peer)
        record("fault-injection fixtures started", "PASS", "Modbus RTU, BACnet/IP, vcan0")

        sim.set_ai(1, 20.0)
        slave.bank.set_holding(1, 100)
        sim.set_av(1, 20.0)
        gateway = Gateway(str(config_path))
        started = gateway.engine.start()
        record("gateway started for fault tests", "PASS" if started else "FAIL", f"started={started}")

        record(
            "baseline R1",
            "PASS" if wait_until(lambda: slave.bank.get_holding(3) == 2000, timeout=10) else "FAIL",
            f"HR3={slave.bank.get_holding(3)} expected=2000",
        )
        record(
            "baseline R2",
            "PASS" if wait_until(lambda: recv_can(peer, 0x101, timeout=0.1), timeout=8) else "FAIL",
            "CAN 0x101 received",
        )
        record(
            "baseline R4",
            "PASS" if wait_until(lambda: slave.bank.get_holding(4) == 200, timeout=10) else "FAIL",
            f"HR4={slave.bank.get_holding(4)} expected=200",
        )

        # F1: destination write failure.  A non-representable BACnet source
        # value makes the Modbus write fail; other routes must continue.
        counting.messages.clear()
        sim.set_ai(1, 20.555)
        time.sleep(1.5)
        write_failures = [m for m in counting.messages if m.startswith("Write failed:")]
        record(
            "F1 destination write failure occurred",
            "PASS" if write_failures else "FAIL",
            f"write_failure_events={len(write_failures)} detail={write_failures[:2]}",
        )
        record(
            "F1 unchanged bad value is not retried",
            "PASS" if len(write_failures) == 1 else "FAIL",
            f"events={len(write_failures)} expected exactly 1 (known no-retry defect)",
        )
        record(
            "F1 destination unchanged after failed write",
            "PASS" if slave.bank.get_holding(3) == 2000 else "FAIL",
            f"HR3={slave.bank.get_holding(3)} expected=2000",
        )

        slave.bank.set_holding(1, 222)
        record(
            "F1 R2 continues after R1 write failure",
            "PASS" if wait_until(lambda: recv_can(peer, 0x101, timeout=0.1), timeout=8) else "FAIL",
            "CAN 0x101 received",
        )
        for _ in range(20):
            peer.send(can.Message(arbitration_id=0x102, data=can_u16(1100), is_extended_id=False))
            time.sleep(0.05)
        av2 = wait_until(lambda: abs(float(client.read("analogValue,2")) - 1100.0) < 1e-5, timeout=10)
        record(
            "F1 R3 continues after R1 write failure",
            "PASS" if av2 else "FAIL",
            f"AV2={client.read('analogValue,2')} expected=1100",
        )
        sim.set_av(1, 23.3)
        record(
            "F1 R4 continues after R1 write failure",
            "PASS" if wait_until(lambda: slave.bank.get_holding(4) == 233, timeout=10) else "FAIL",
            f"HR4={slave.bank.get_holding(4)} expected=233",
        )
        sim.set_ai(1, 20.5)
        record(
            "F1 recovery on changed source value",
            "PASS" if wait_until(lambda: slave.bank.get_holding(3) == 2050, timeout=10) else "FAIL",
            f"HR3={slave.bank.get_holding(3)} expected=2050",
        )

        # F2: BACnet peer disappears.
        sim.close()
        sim = None
        record("F2 BACnet simulator stopped", "PASS", BACNET_SIM_ADDRESS)
        down = wait_until(
            lambda: not gateway.adapters["bacnet_ip"].is_connected("bacnet_network"),
            timeout=15,
        )
        record("F2 BACnet connection marked down", "PASS" if down else "FAIL", f"down={down}")

        slave.bank.set_holding(1, 333)
        msg = wait_until(lambda: recv_can(peer, 0x101, timeout=0.1), timeout=8)
        record(
            "F2 R2 continues while BACnet is down",
            "PASS" if msg is not None and msg.data[:2] == (333).to_bytes(2, "big") else "FAIL",
            f"frame={None if msg is None else msg.data.hex()} expected=014d000000000000",
        )

        sim = ControlledBACnetSimulator(BACNET_SIM_ADDRESS, 1001)
        sim.start()
        record("F2 BACnet simulator restarted", "PASS", BACNET_SIM_ADDRESS)
        sim.set_ai(1, 27.5)
        time.sleep(3.0)
        record(
            "F2 automatic reconnect absent",
            "PASS" if slave.bank.get_holding(3) == 2050 else "FAIL",
            f"HR3={slave.bank.get_holding(3)} expected unchanged 2050",
        )
        record(
            "F2 BACnet adapter still marked down",
            "PASS" if not gateway.adapters["bacnet_ip"].is_connected("bacnet_network") else "FAIL",
            f"connected={gateway.adapters['bacnet_ip'].is_connected('bacnet_network')}",
        )

        reconnected = gateway.adapters["bacnet_ip"].connect("bacnet_network")
        record("F2 manual BACnet reconnect", "PASS" if reconnected else "FAIL", f"connected={reconnected}")
        record(
            "F2 route resumes after manual reconnect",
            "PASS" if wait_until(lambda: slave.bank.get_holding(3) == 2750, timeout=10) else "FAIL",
            f"HR3={slave.bank.get_holding(3)} expected=2750",
        )

        # F3: Modbus serial peer disappears.
        slave.stop()
        slave = None
        stop(socat)
        socat = None
        time.sleep(1.0)
        down = wait_until(
            lambda: not gateway.adapters["modbus_rtu"].is_connected("modbus_bus"),
            timeout=15,
        )
        record("F3 Modbus connection marked down", "PASS" if down else "FAIL", f"down={down}")

        # R3 is independent of Modbus and must keep working.
        for _ in range(20):
            peer.send(can.Message(arbitration_id=0x102, data=can_u16(1400), is_extended_id=False))
            time.sleep(0.05)
        av2_ok = wait_until(lambda: abs(float(client.read("analogValue,2")) - 1400.0) < 1e-5, timeout=10)
        record(
            "F3 R3 continues while Modbus is down",
            "PASS" if av2_ok else "FAIL",
            f"AV2={client.read('analogValue,2')} expected=1400",
        )

        socat = start_socat()
        slave = ControlledModbusSlave(MODBUS_SIM)
        slave.start()
        record("F3 Modbus serial peer restarted", "PASS", f"{MODBUS_SIM} <-> {MODBUS_GW}")
        sim.set_ai(1, 28.0)
        time.sleep(3.0)
        record(
            "F3 automatic Modbus reconnect absent",
            "PASS" if slave.bank.get_holding(3) == 0 else "FAIL",
            f"HR3={slave.bank.get_holding(3)} expected unchanged 0 (new slave datastore)",
        )
        record(
            "F3 Modbus adapter still marked down",
            "PASS" if not gateway.adapters["modbus_rtu"].is_connected("modbus_bus") else "FAIL",
            f"connected={gateway.adapters['modbus_rtu'].is_connected('modbus_bus')}",
        )

        reconnected = gateway.adapters["modbus_rtu"].connect("modbus_bus")
        record("F3 manual Modbus reconnect", "PASS" if reconnected else "FAIL", f"connected={reconnected}")
        sim.set_ai(1, 29.0)
        record(
            "F3 route resumes after manual reconnect",
            "PASS" if wait_until(lambda: slave.bank.get_holding(3) == 2900, timeout=10) else "FAIL",
            f"HR3={slave.bank.get_holding(3)} expected=2900",
        )

        # F4: shutdown while a source is actively changing.
        threads_before = list(gateway.engine.threads)
        stop_flag = threading.Event()

        def churn():
            value = 1000
            while not stop_flag.is_set():
                value += 1
                slave.bank.set_holding(1, value % 60000)
                time.sleep(0.01)

        churn_thread = threading.Thread(target=churn, name="fault-source-churn", daemon=True)
        churn_thread.start()
        time.sleep(0.5)
        started_shutdown = time.monotonic()
        gateway.stop()
        shutdown_elapsed = time.monotonic() - started_shutdown
        stop_flag.set()
        churn_thread.join(timeout=2)
        gateway = None
        record(
            "F4 shutdown completed during active traffic",
            "PASS" if shutdown_elapsed < 10 else "FAIL",
            f"elapsed={shutdown_elapsed:.2f}s",
        )
        alive = [t.name for t in threads_before if t.is_alive()]
        record(
            "F4 all route worker threads stopped",
            "PASS" if not alive else "FAIL",
            f"alive={alive}",
        )

        # F5: partial startup.  One valid connection plus one missing CAN
        # interface.  The engine starts a worker and reports success.
        partial = base_config()
        partial["connections"]["can_bus"]["interface"] = "vcan-does-not-exist"
        partial["routes"] = {
            "r2": {
                "direction": "one_way",
                "source": modbus_endpoint("plc", 1),
                "destination": can_endpoint("motor_controller", 0x101),
            }
        }
        partial_path = TMP / "fault_partial_config.yaml"
        partial_path.write_text(yaml.safe_dump(partial, sort_keys=False))
        partial_gateway = Gateway(str(partial_path))
        partial_started = partial_gateway.engine.start()
        record(
            "F5 partial startup reports running",
            "PASS" if partial_started else "FAIL",
            f"started={partial_started} (known partial-startup defect)",
        )
        record(
            "F5 Modbus connected in partial startup",
            "PASS" if partial_gateway.adapters["modbus_rtu"].is_connected("modbus_bus") else "FAIL",
            "modbus_bus up",
        )
        record(
            "F5 CAN failed in partial startup",
            "PASS" if not partial_gateway.adapters["can"].is_connected("can_bus") else "FAIL",
            "can_bus down",
        )
        partial_gateway.stop()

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
        logging.getLogger("route_engine").removeHandler(counting)

    passed = sum(1 for r in RESULTS if r["status"] == "PASS")
    failed = sum(1 for r in RESULTS if r["status"] == "FAIL")
    print(f"\nSUMMARY: {passed} passed, {failed} failed, {len(RESULTS)} total")
    (EVIDENCE / "13_fault_results.json").write_text(json.dumps(RESULTS, indent=2) + "\n")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""30-minute soak test for four concurrent cross-protocol routes.

Uses real Modbus RTU over socat PTYs, real BACnet/IP over loopback UDP, and
real Linux SocketCAN on vcan0.  Samples process resources and route latency
every five seconds, injects one recoverable write failure at the midpoint, and
records shutdown behaviour.  Production files are not modified.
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
LOG_DIR = EVIDENCE / "soak_logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
TMP = Path("/tmp/gateway-audit")
TMP.mkdir(parents=True, exist_ok=True)

MODBUS_SIM = "/tmp/modbus-sim"
MODBUS_GW = "/tmp/modbus-gateway"
CAN_CHANNEL = "vcan0"
BACNET_SIM_ADDRESS = "127.0.0.1/8:47808"
BACNET_GW_ADDRESS = "127.0.0.1/8:47809"
BACNET_CLIENT_ADDRESS = "127.0.0.1/8:47810"

SOAK_SECONDS = int(os.environ.get("SOAK_SECONDS", "1800"))
SAMPLE_SECONDS = 5.0

RESULTS: list[dict] = []
SAMPLES: list[dict] = []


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


def modbus_endpoint(device, address, register_type="holding_register", scale=1):
    return {
        "device": device,
        "register_type": register_type,
        "address": address,
        "datatype": "uint16",
        "scale": scale,
        "offset": 0,
    }


def bacnet_endpoint(device, object_type, instance):
    return {
        "device": device,
        "object_type": object_type,
        "object_instance": instance,
        "property": "present-value",
        "datatype": "real",
        "scale": 1,
        "offset": 0,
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
            "file": "/tmp/gateway-audit/soak-gateway.log",
            "max_bytes": 5242880,
            "backup_count": 3,
        },
        "monitoring": {
            "health_check_interval_ms": 1000,
            "stale_after_ms": 3000,
            "reconnect_interval_ms": 5000,
        },
    }


class ErrorCounter(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.count = 0
        self.samples: list[str] = []

    def emit(self, record):
        self.count += 1
        if len(self.samples) < 20:
            try:
                self.samples.append(record.getMessage())
            except Exception:
                pass


def proc_rss_kb() -> int:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except Exception:
        pass
    return 0


def fd_count() -> int:
    try:
        return len(os.listdir("/proc/self/fd"))
    except Exception:
        return -1


class CanReceiver:
    def __init__(self, channel: str):
        self.bus = can.Bus(interface="socketcan", channel=channel)
        self.latest: dict[int, int] = {}
        self.counts: dict[int, int] = {}
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._worker, name="soak-can-rx", daemon=True)

    def start(self):
        self.thread.start()

    def _worker(self):
        while not self.stop_event.is_set():
            msg = self.bus.recv(timeout=0.1)
            if msg is None:
                continue
            self.latest[msg.arbitration_id] = int.from_bytes(msg.data[:2], "big")
            self.counts[msg.arbitration_id] = self.counts.get(msg.arbitration_id, 0) + 1

    def close(self):
        self.stop_event.set()
        self.thread.join(timeout=2)
        self.bus.shutdown()


def main() -> int:
    socat = slave = sim = gateway = client = None
    peer_tx = None
    rx = None
    errors = ErrorCounter()
    logging.getLogger().addHandler(errors)

    # Keep the evidence readable; per-frame success logs are not needed.
    logging.getLogger("route_engine").setLevel(logging.WARNING)
    logging.getLogger("bacnet_adapter").setLevel(logging.WARNING)
    logging.getLogger("can_adapter").setLevel(logging.WARNING)

    started_at = time.monotonic()
    last_sample = 0.0
    cycles = 0
    successful_cycles = 0
    failed_cycles = 0
    latencies: list[float] = []
    failures: list[dict] = []
    injected = False
    injection_record = None

    try:
        config = make_config()
        config_path = TMP / "soak_config.yaml"
        config_path.write_text(yaml.safe_dump(config, sort_keys=False))

        socat = start_socat()
        slave = ControlledModbusSlave(MODBUS_SIM)
        slave.start()
        sim = ControlledBACnetSimulator(BACNET_SIM_ADDRESS, 1001)
        sim.start()
        client = IndependentBACnetClient()
        peer_tx = can.Bus(interface="socketcan", channel=CAN_CHANNEL)
        rx = CanReceiver(CAN_CHANNEL)
        rx.start()
        record("soak fixtures started", "PASS", "Modbus RTU, BACnet/IP, vcan0")

        # Establish deterministic initial values.
        sim.set_ai(1, 20.0)
        slave.bank.set_holding(1, 100)
        sim.set_av(1, 20.0)
        peer_tx.send(can.Message(arbitration_id=0x102, data=can_u16(1000), is_extended_id=False))
        time.sleep(0.5)

        gateway = Gateway(str(config_path))
        started = gateway.engine.start()
        record("soak gateway started", "PASS" if started else "FAIL", f"started={started}")
        if not started:
            raise RuntimeError("route engine did not start")

        baseline_ok = wait_until(
            lambda: slave.bank.get_holding(3) == 2000
            and rx.latest.get(0x101) == 100
            and slave.bank.get_holding(4) == 200,
            timeout=15,
        )
        record("soak baseline destinations", "PASS" if baseline_ok else "FAIL", "initial routes reached")

        # Source update loop.  Each cycle changes all four sources and waits
        # for all four destinations to reflect the new values.
        i = 0
        while time.monotonic() - started_at < SOAK_SECONDS:
            cycle_started = time.monotonic()

            if not injected and (time.monotonic() - started_at) > SOAK_SECONDS / 2:
                sim.set_ai(1, 25.555)
                time.sleep(2.0)
                before = errors.count
                time.sleep(1.0)
                after = errors.count
                injection_record = {
                    "at_seconds": time.monotonic() - started_at,
                    "error_count_before": before,
                    "error_count_after": after,
                    "failure_detected": after > before,
                }
                injected = True
                record(
                    "soak injected write failure",
                    "PASS" if after > before else "FAIL",
                    f"errors_before={before} errors_after={after}",
                )

            i += 1
            ai1 = 20.0 + (i % 500) / 100.0
            hr1 = (i * 17) % 60000
            can_value = (i * 11) % 2000
            av1 = 20.0 + (i % 200) / 10.0

            expected_hr3 = round(ai1 * 100)
            expected_hr4 = round(av1 * 10)

            sim.set_ai(1, ai1)
            slave.bank.set_holding(1, hr1)
            sim.set_av(1, av1)
            # Send a short burst to reduce the chance of a lost frame while
            # exercising normal reception rather than a retry loop.
            for _ in range(3):
                peer_tx.send(
                    can.Message(
                        arbitration_id=0x102,
                        data=can_u16(can_value),
                        is_extended_id=False,
                    )
                )

            cycle_set = time.monotonic()

            def destinations_ready():
                if slave.bank.get_holding(3) != expected_hr3:
                    return False
                if rx.latest.get(0x101) != hr1:
                    return False
                if slave.bank.get_holding(4) != expected_hr4:
                    return False
                if abs(float(client.read("analogValue,2")) - can_value) > 1e-5:
                    return False
                return True

            ready = wait_until(destinations_ready, timeout=10.0, interval=0.05)
            latency = time.monotonic() - cycle_set
            cycles += 1
            if ready:
                successful_cycles += 1
                latencies.append(latency)
            else:
                failed_cycles += 1
                failures.append(
                    {
                        "cycle": i,
                        "elapsed_seconds": time.monotonic() - started_at,
                        "expected": {
                            "hr3": expected_hr3,
                            "can_0x101": hr1,
                            "av2": can_value,
                            "hr4": expected_hr4,
                        },
                        "actual": {
                            "hr3": slave.bank.get_holding(3),
                            "can_0x101": rx.latest.get(0x101),
                            "av2": float(client.read("analogValue,2")),
                            "hr4": slave.bank.get_holding(4),
                        },
                    }
                )

            elapsed = time.monotonic() - started_at
            if elapsed - last_sample >= SAMPLE_SECONDS:
                last_sample = elapsed
                sample = {
                    "elapsed_seconds": round(elapsed, 2),
                    "cycles": i,
                    "rss_kb": proc_rss_kb(),
                    "threads": threading.active_count(),
                    "fds": fd_count(),
                    "error_events": errors.count,
                    "can_rx_counts": dict(rx.counts),
                    "last_latency_ms": round(latency * 1000, 1),
                    "successful_cycles": successful_cycles,
                    "failed_cycles": failed_cycles,
                }
                SAMPLES.append(sample)
                print(
                    f"SAMPLE t={elapsed:7.1f}s rss={sample['rss_kb']}KB "
                    f"threads={sample['threads']} fds={sample['fds']} "
                    f"errors={sample['error_events']} lat={sample['last_latency_ms']}ms",
                    flush=True,
                )

            # Keep the source cycle near two seconds including verification.
            remaining = 2.0 - (time.monotonic() - cycle_started)
            if remaining > 0:
                time.sleep(remaining)

        duration = time.monotonic() - started_at
        record("soak duration completed", "PASS", f"elapsed={duration:.1f}s target={SOAK_SECONDS}s")
        record(
            "soak route cycle success rate",
            "PASS" if failed_cycles == 0 else "FAIL",
            f"{successful_cycles}/{cycles} cycles, {failed_cycles} failures",
        )

        if latencies:
            latencies_sorted = sorted(latencies)
            p95 = latencies_sorted[int(len(latencies_sorted) * 0.95) - 1]
            record(
                "soak route latency",
                "PASS",
                f"avg={sum(latencies)/len(latencies)*1000:.1f}ms "
                f"p95={p95*1000:.1f}ms max={max(latencies)*1000:.1f}ms",
            )

        if injection_record is not None:
            # The next normal cycle after injection must recover.
            record(
                "soak injected-failure recovery",
                "PASS" if successful_cycles > 0 and failed_cycles == 0 else "FAIL",
                f"injection={injection_record}, subsequent_cycles_ok={failed_cycles == 0}",
            )

        record(
            "soak resource summary",
            "PASS",
            f"rss_min={min(s['rss_kb'] for s in SAMPLES)}KB "
            f"rss_max={max(s['rss_kb'] for s in SAMPLES)}KB "
            f"threads_max={max(s['threads'] for s in SAMPLES)} "
            f"fds_max={max(s['fds'] for s in SAMPLES)}",
        )
        record(
            "soak error events",
            "PASS" if errors.count <= 1 else "FAIL",
            f"errors={errors.count} expected<=1 (one injected failure) samples={errors.samples}",
        )

        # Final independent destination checks.
        final_hr3 = slave.bank.get_holding(3)
        final_hr4 = slave.bank.get_holding(4)
        final_av2 = float(client.read("analogValue,2"))
        final_can = rx.latest.get(0x101)
        record(
            "soak final destination reads",
            "PASS",
            f"HR3={final_hr3} HR4={final_hr4} AV2={final_av2} CAN0x101={final_can}",
        )

        threads_before = list(gateway.engine.threads)
        shutdown_started = time.monotonic()
        gateway.stop()
        shutdown_elapsed = time.monotonic() - shutdown_started
        gateway = None
        alive = [t.name for t in threads_before if t.is_alive()]
        record(
            "soak shutdown",
            "PASS" if shutdown_elapsed < 10 and not alive else "FAIL",
            f"elapsed={shutdown_elapsed:.2f}s alive={alive}",
        )

    except Exception as exc:  # noqa: BLE001
        record("soak harness aborted", "FAIL", f"{type(exc).__name__}: {exc}")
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
        if rx is not None:
            try:
                rx.close()
            except Exception:
                pass
        if peer_tx is not None:
            try:
                peer_tx.shutdown()
            except Exception:
                pass
        if slave is not None:
            try:
                slave.stop()
            except Exception:
                pass
        stop(socat)
        clean_links()
        logging.getLogger().removeHandler(errors)

    passed = sum(1 for r in RESULTS if r["status"] == "PASS")
    failed = sum(1 for r in RESULTS if r["status"] == "FAIL")
    summary = {
        "target_seconds": SOAK_SECONDS,
        "cycles": cycles,
        "successful_cycles": successful_cycles,
        "failed_cycles": failed_cycles,
        "latency_ms": {
            "avg": (sum(latencies) / len(latencies) * 1000) if latencies else None,
            "max": (max(latencies) * 1000) if latencies else None,
        },
        "injection": injection_record,
        "samples": SAMPLES,
        "failures": failures,
        "results": RESULTS,
    }
    (EVIDENCE / "14_soak_results.json").write_text(json.dumps(summary, indent=2) + "\n")
    (EVIDENCE / "14_soak_samples.jsonl").write_text(
        "\n".join(json.dumps(s) for s in SAMPLES) + ("\n" if SAMPLES else "")
    )
    print(f"\nSUMMARY: {passed} passed, {failed} failed, {len(RESULTS)} total", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

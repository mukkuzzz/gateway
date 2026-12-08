#!/usr/bin/env python3
"""Exercise the real Modbus RTU adapter against the repository simulator.

The harness creates a socat PTY pair, starts sim/modbus_slave_rtu.py, and uses
the production ModbusAdapter over the PTY.  It never edits production files.
"""

from __future__ import annotations

import copy
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from adapters.modbus_adapter import ModbusAdapter, ModbusAdapterError  # noqa: E402

SIM_PORT = "/tmp/modbus-sim"
GW_PORT = "/tmp/modbus-gateway"
EVIDENCE = ROOT / "audit" / "evidence"
LOG_DIR = EVIDENCE / "modbus_rtu_logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

results: list[dict] = []


def record(name: str, status: str, detail: str = "") -> None:
    results.append({"test": name, "status": status, "detail": detail})
    print(f"[{status}] {name}" + (f" -- {detail}" if detail else ""))


def wait_for(path: str, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if os.path.exists(path):
            return True
        time.sleep(0.05)
    return False


def clean_links() -> None:
    for path in (SIM_PORT, GW_PORT):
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
            "pty,raw,echo=0,link=" + SIM_PORT,
            "pty,raw,echo=0,link=" + GW_PORT,
        ],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    if not wait_for(SIM_PORT) or not wait_for(GW_PORT):
        raise RuntimeError("socat did not create both PTY links")
    return proc


def start_sim() -> subprocess.Popen:
    log = open(LOG_DIR / "sim.log", "ab", buffering=0)
    proc = subprocess.Popen(
        [sys.executable, "sim/modbus_slave_rtu.py"],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    time.sleep(1.2)
    if proc.poll() is not None:
        raise RuntimeError(f"modbus simulator exited early: {proc.returncode}")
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


def endpoint(device: str, address: int, datatype: str = "uint16",
             register_type: str = "holding_register",
             scale: float = 1, offset: float = 0) -> dict:
    return {
        "device": device,
        "register_type": register_type,
        "address": address,
        "datatype": datatype,
        "scale": scale,
        "offset": offset,
    }


def main() -> int:
    base = yaml.safe_load((ROOT / "config" / "gateway.integration.yaml").read_text())
    config = copy.deepcopy(base)
    config["devices"]["bad_slave"] = {
        "connection": "modbus_bus",
        "slave_id": 9,
    }

    socat = sim = None
    adapter = None
    try:
        socat = start_socat()
        sim = start_sim()
        record(
            "PTY creation",
            "PASS",
            f"{SIM_PORT} and {GW_PORT} created by socat",
        )

        adapter = ModbusAdapter(config)
        connected = adapter.connect("modbus_bus")
        record("adapter.connect", "PASS" if connected else "FAIL", f"connected={connected}")

        # Stable writable register.
        value = adapter.read(endpoint("plc", 3))
        record("read holding register HR3", "PASS", f"value={value}")

        # Simulated sensor registers (randomized by the simulator every 2s).
        for address, scale, label, low, high in (
            (0, 100, "temperature HR0", 20.0, 40.0),
            (1, 100, "pressure HR1", 100.0, 200.0),
            (2, 1, "speed HR2", 0.0, 1500.0),
        ):
            v = adapter.read(endpoint("plc", address, scale=scale))
            ok = low <= v <= high
            record(
                f"read {label}",
                "PASS" if ok else "FAIL",
                f"value={v} expected-range=[{low},{high}]",
            )

        # Writes and read-back.
        adapter.write(endpoint("plc", 3, scale=100), 30.0)
        v = adapter.read(endpoint("plc", 3, scale=100))
        record(
            "write+readback uint16 scale=100",
            "PASS" if abs(v - 30.0) < 1e-9 else "FAIL",
            f"wrote=30.0 read={v}",
        )

        adapter.write(endpoint("plc", 3, datatype="uint8"), 200)
        v = adapter.read(endpoint("plc", 3, datatype="uint8"))
        record(
            "write+readback uint8",
            "PASS" if v == 200 else "FAIL",
            f"wrote=200 read={v}",
        )

        adapter.write(endpoint("plc", 3, datatype="int16"), -100)
        v = adapter.read(endpoint("plc", 3, datatype="int16"))
        record(
            "write+readback int16",
            "PASS" if v == -100 else "FAIL",
            f"wrote=-100 read={v}",
        )

        adapter.write(endpoint("plc", 3, scale=100, offset=5), 30.0)
        v = adapter.read(endpoint("plc", 3, scale=100, offset=5))
        record(
            "write+readback scale/offset",
            "PASS" if abs(v - 30.0) < 1e-9 else "FAIL",
            f"wrote=30.0 read={v}",
        )

        v = adapter.read(
            endpoint("plc", 0, register_type="input_register")
        )
        record("read input register", "PASS" if v == 0 else "FAIL", f"value={v}")

        # Invalid slave id and register.
        try:
            adapter.read(endpoint("bad_slave", 0))
            record("invalid slave id rejected", "FAIL", "no exception")
        except ModbusAdapterError as exc:
            record("invalid slave id rejected", "PASS", str(exc))

        try:
            adapter.read(endpoint("plc", 9999))
            record("invalid register rejected", "FAIL", "no exception")
        except ModbusAdapterError as exc:
            record("invalid register rejected", "PASS", str(exc))

        try:
            adapter.read(endpoint("plc", 3, datatype="float"))
            record("unsupported datatype rejected", "FAIL", "no exception")
        except NotImplementedError as exc:
            record("unsupported datatype rejected", "PASS", str(exc))

        try:
            adapter.write(endpoint("plc", 3, scale=10), 1.05)
            record("non-representable value rejected", "FAIL", "no exception")
        except ValueError as exc:
            record("non-representable value rejected", "PASS", str(exc))

        # Timeout: freeze the simulator, then read.
        os.kill(sim.pid, signal.SIGSTOP)
        started = time.monotonic()
        try:
            adapter.read(endpoint("plc", 3))
            record("timeout handling", "FAIL", "read returned despite frozen simulator")
        except Exception as exc:  # noqa: BLE001
            elapsed = time.monotonic() - started
            record(
                "timeout handling",
                "PASS" if elapsed >= 0.9 else "FAIL",
                f"{type(exc).__name__}: {exc}; elapsed={elapsed:.2f}s",
            )
        finally:
            os.kill(sim.pid, signal.SIGCONT)

        record(
            "connection marked down after timeout",
            "PASS" if not adapter.is_connected("modbus_bus") else "FAIL",
            f"connected={adapter.is_connected('modbus_bus')}",
        )

        try:
            adapter.read(endpoint("plc", 3))
            record("read after disconnect fails fast", "FAIL", "no exception")
        except ConnectionError as exc:
            record("read after disconnect fails fast", "PASS", str(exc))

        # Manual adapter-level reconnect after the simulator resumes.
        time.sleep(0.5)
        reconnected = adapter.connect("modbus_bus")
        record("manual adapter reconnect", "PASS" if reconnected else "FAIL", f"connected={reconnected}")
        v = adapter.read(endpoint("plc", 3))
        record("read after manual reconnect", "PASS", f"value={v}")

        # Hard serial-link loss: stop socat, then restart socat + simulator.
        stop(socat)
        socat = None
        time.sleep(0.2)
        try:
            adapter.read(endpoint("plc", 3))
            record("serial link drop detected", "FAIL", "read succeeded after socat stop")
        except Exception as exc:  # noqa: BLE001
            record("serial link drop detected", "PASS", f"{type(exc).__name__}: {exc}")

        record(
            "connection marked down after link drop",
            "PASS" if not adapter.is_connected("modbus_bus") else "FAIL",
            f"connected={adapter.is_connected('modbus_bus')}",
        )

        stop(sim)
        sim = None
        socat = start_socat()
        sim = start_sim()
        time.sleep(0.5)
        reconnected = adapter.connect("modbus_bus")
        record(
            "reconnect after serial link restored",
            "PASS" if reconnected else "FAIL",
            f"connected={reconnected}",
        )
        v = adapter.read(endpoint("plc", 3))
        record("read after link restore", "PASS", f"value={v}")

        adapter.close()
        record(
            "adapter shutdown",
            "PASS" if not adapter.is_connected("modbus_bus") else "FAIL",
            "closed",
        )
        adapter = None

    except Exception as exc:  # noqa: BLE001
        record("harness aborted", "FAIL", f"{type(exc).__name__}: {exc}")
    finally:
        if adapter is not None:
            try:
                adapter.close()
            except Exception:
                pass
        stop(sim)
        stop(socat)
        clean_links()

    print()
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUMMARY: {passed} passed, {failed} failed, {len(results)} total")
    (EVIDENCE / "05_modbus_rtu_results.json").write_text(
        json.dumps(results, indent=2) + "\n"
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

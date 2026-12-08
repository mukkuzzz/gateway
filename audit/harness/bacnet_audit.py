#!/usr/bin/env python3
"""Exercise the real BACnet/IP adapter against the repository simulator.

Starts sim/bacnet_device.py as a separate process and uses the production
BACnetAdapter over real UDP.  A second, independent BACnet Application is used
to verify writes.  Production files are not modified.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bacpypes3.apdu import ErrorRejectAbortNack  # noqa: E402
from bacpypes3.app import Application  # noqa: E402
from bacpypes3.argparse import SimpleArgumentParser  # noqa: E402

from adapters.bacnet_adapter import BACnetAdapter, BACnetAdapterError  # noqa: E402

EVIDENCE = ROOT / "audit" / "evidence"
LOG_DIR = EVIDENCE / "bacnet_logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
SIM_ADDRESS = "127.0.0.1/8:47808"
GW_ADDRESS = "127.0.0.1/8:47809"
CLIENT_ADDRESS = "127.0.0.1/8:47810"
SIM_INSTANCE = 1001
GW_INSTANCE = 9000
CLIENT_INSTANCE = 9100
REMOTE = "127.0.0.1:47808"

results: list[dict] = []


def record(name: str, status: str, detail: str = "") -> None:
    results.append({"test": name, "status": status, "detail": detail})
    print(f"[{status}] {name}" + (f" -- {detail}" if detail else ""))


class IndependentBACnetClient:
    """Minimal BACnet client running on its own event loop thread."""

    def __init__(self) -> None:
        parser = SimpleArgumentParser()
        args = parser.parse_args(
            [
                "--name",
                "Audit-Independent-Client",
                "--instance",
                str(CLIENT_INSTANCE),
                "--address",
                CLIENT_ADDRESS,
            ]
        )
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.app: Application | None = None
        self.thread = threading.Thread(
            target=self._worker, args=(args,), name="audit-bacnet-client", daemon=True
        )
        self.thread.start()
        if not self.ready.wait(timeout=10):
            raise RuntimeError("independent BACnet client failed to start")

    def _worker(self, args) -> None:
        asyncio.set_event_loop(self.loop)

        async def create_app():
            return Application.from_args(args)

        try:
            self.app = self.loop.run_until_complete(create_app())
            self.ready.set()
            self.loop.run_forever()
        finally:
            pending = asyncio.all_tasks(self.loop)
            for task in pending:
                task.cancel()
            if pending:
                self.loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
            self.loop.close()

    def _run(self, coro, timeout=10):
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return future.result(timeout=timeout)

    def read(self, object_id: str, prop: str = "present-value"):
        return self._run(
            self.app.read_property(REMOTE, object_id, prop)
        )

    def write(self, object_id: str, value, priority=8):
        return self._run(
            self.app.write_property(
                REMOTE, object_id, "present-value", value, priority=priority
            )
        )

    def close(self) -> None:
        if self.app is not None:
            self.app.close()
            self.app = None
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        if self.thread.is_alive():
            self.thread.join(timeout=5)


def wait_for_sim(proc: subprocess.Popen, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"BACnet simulator exited early: {proc.returncode}")
        time.sleep(0.2)
        # Probe readiness through a short UDP-independent wait; the adapter
        # connect/read path is the real readiness test.
        if time.monotonic() + 0.0 >= deadline:
            break
    time.sleep(1.0)


def start_sim() -> subprocess.Popen:
    log = open(LOG_DIR / "sim.log", "ab", buffering=0)
    proc = subprocess.Popen(
        [
            sys.executable,
            "sim/bacnet_device.py",
            "--name",
            "Audit-BACnet-Simulator",
            "--instance",
            str(SIM_INSTANCE),
            "--address",
            SIM_ADDRESS,
        ],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    time.sleep(2.0)
    if proc.poll() is not None:
        raise RuntimeError(f"BACnet simulator exited early: {proc.returncode}")
    return proc


def stop(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
            proc.wait(timeout=5)


def make_config() -> dict:
    return {
        "connections": {
            "bacnet_network": {
                "protocol": "bacnet_ip",
                "local_address": GW_ADDRESS,
                "local_device_instance": GW_INSTANCE,
            }
        },
        "devices": {
            "building_controller": {
                "connection": "bacnet_network",
                "device_instance": SIM_INSTANCE,
                "remote_address": REMOTE,
            }
        },
    }


def endpoint(
    object_type: str = "analog-input",
    instance: int = 1,
    datatype: str = "real",
    scale: float = 1,
    offset: float = 0,
) -> dict:
    return {
        "device": "building_controller",
        "object_type": object_type,
        "object_instance": instance,
        "property": "present-value",
        "datatype": datatype,
        "scale": scale,
        "offset": offset,
    }


def main() -> int:
    sim = None
    adapter = None
    client = None
    try:
        sim = start_sim()
        record("BACnet simulator started", "PASS", f"listening {SIM_ADDRESS}")

        adapter = BACnetAdapter(make_config())
        connected = adapter.connect()
        record("adapter.connect", "PASS" if connected else "FAIL", f"connected={connected}")

        client = IndependentBACnetClient()
        record("independent BACnet client started", "PASS", CLIENT_ADDRESS)

        for instance, label, low, high in (
            (1, "AI1 temperature", 20.0, 40.0),
            (2, "AI2 pressure", 100.0, 200.0),
            (3, "AI3 speed", 0.0, 1500.0),
        ):
            v = adapter.read(endpoint("analog-input", instance))
            ok = low <= float(v) <= high
            record(
                f"read {label}",
                "PASS" if ok else "FAIL",
                f"value={v} expected-range=[{low},{high}]",
            )

        v = adapter.read(endpoint("analog-value", 1))
        record("read AV1 setpoint", "PASS" if isinstance(v, float) else "FAIL", f"value={v}")

        adapter.write(endpoint("analog-value", 1), 30.0)
        independent = client.read("analogValue,1")
        record(
            "write AV1 + independent read",
            "PASS" if abs(float(independent) - 30.0) < 1e-5 else "FAIL",
            f"wrote=30.0 independent-read={independent}",
        )

        adapter.write(endpoint("analog-value", 1, scale=10, offset=2), 30.0)
        raw = client.read("analogValue,1")
        v = adapter.read(endpoint("analog-value", 1, scale=10, offset=2))
        record(
            "write AV1 scale/offset + independent read",
            "PASS" if abs(float(raw) - 280.0) < 1e-5 and abs(float(v) - 30.0) < 1e-5 else "FAIL",
            f"raw={raw} engineering={v}",
        )

        client.write("analogValue,1", 25.0, priority=8)
        record("independent client write AV1", "PASS", f"value={client.read('analogValue,1')}")

        try:
            adapter.write(endpoint("analog-input", 1), 25.0)
            record("analog-input write rejected", "FAIL", "no exception")
        except PermissionError as exc:
            record("analog-input write rejected", "PASS", str(exc))

        try:
            adapter.read(endpoint("analog-input", 1, datatype="string"))
            record("unsupported datatype rejected", "FAIL", "no exception")
        except NotImplementedError as exc:
            record("unsupported datatype rejected", "PASS", str(exc))

        try:
            adapter.read(endpoint("analog-input", 1, scale=0))
            record("invalid scale rejected", "FAIL", "no exception")
        except ValueError as exc:
            record("invalid scale rejected", "PASS", str(exc))

        try:
            adapter.read(endpoint("analog-input", 99))
            record("protocol rejection for missing object", "FAIL", "no exception")
        except BACnetAdapterError as exc:
            record("protocol rejection for missing object", "PASS", str(exc))
        record(
            "connection survives protocol rejection",
            "PASS" if adapter.is_connected("bacnet_network") else "FAIL",
            f"connected={adapter.is_connected('bacnet_network')}",
        )

        # Timeout handling with a short request timeout.
        short = BACnetAdapter(make_config(), request_timeout=1.0)
        short.connect()
        os.kill(sim.pid, signal.SIGSTOP)
        started = time.monotonic()
        try:
            short.read(endpoint("analog-input", 1))
            record("BACnet timeout handling", "FAIL", "read returned while simulator frozen")
        except Exception as exc:  # noqa: BLE001
            elapsed = time.monotonic() - started
            record(
                "BACnet timeout handling",
                "PASS" if elapsed >= 0.8 else "FAIL",
                f"{type(exc).__name__}: {exc}; elapsed={elapsed:.2f}s",
            )
        finally:
            os.kill(sim.pid, signal.SIGCONT)
        record(
            "short adapter marked down after timeout",
            "PASS" if not short.is_connected("bacnet_network") else "FAIL",
            f"connected={short.is_connected('bacnet_network')}",
        )
        short.close()

        # Stop simulator, verify failure, then restart and reconnect.
        stop(sim)
        sim = None
        time.sleep(0.5)
        try:
            adapter.read(endpoint("analog-input", 1))
            record("simulator disappearance detected", "FAIL", "read succeeded")
        except Exception as exc:  # noqa: BLE001
            record(
                "simulator disappearance detected",
                "PASS",
                f"{type(exc).__name__}: {exc}",
            )
        record(
            "adapter connection closed after simulator loss",
            "PASS" if not adapter.is_connected("bacnet_network") else "FAIL",
            f"connected={adapter.is_connected('bacnet_network')}",
        )

        sim = start_sim()
        time.sleep(1.0)
        reconnected = adapter.connect()
        record(
            "adapter reconnect after simulator restart",
            "PASS" if reconnected else "FAIL",
            f"connected={reconnected}",
        )
        v = adapter.read(endpoint("analog-input", 1))
        record("read after simulator restart", "PASS", f"value={v}")

        loop_thread = adapter.loop_thread
        adapter.close()
        record(
            "adapter shutdown",
            "PASS" if not adapter.is_connected("bacnet_network") else "FAIL",
            "closed",
        )
        if loop_thread is not None:
            record(
                "event loop thread stopped",
                "PASS" if not loop_thread.is_alive() else "FAIL",
                f"alive={loop_thread.is_alive()}",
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
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        stop(sim)

    print()
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUMMARY: {passed} passed, {failed} failed, {len(results)} total")
    (EVIDENCE / "06_bacnet_results.json").write_text(
        json.dumps(results, indent=2) + "\n"
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

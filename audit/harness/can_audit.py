#!/usr/bin/env python3
"""Exercise the real CANAdapter over Linux SocketCAN (vcan0).

Uses a separate python-can bus as an independent peer node.  Production files
are not modified.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import can  # noqa: E402

from adapters.can_adapter import CANAdapter, CANAdapterError  # noqa: E402

EVIDENCE = ROOT / "audit" / "evidence"
CHANNEL = "vcan0"
results: list[dict] = []


def record(name: str, status: str, detail: str = "") -> None:
    results.append({"test": name, "status": status, "detail": detail})
    print(f"[{status}] {name}" + (f" -- {detail}" if detail else ""))


def make_config(interface=CHANNEL):
    return {
        "connections": {
            "can_bus": {
                "protocol": "can",
                "interface": interface,
                "bitrate": 500000,
            }
        },
        "devices": {
            "motor_controller": {"connection": "can_bus"},
        },
    }


def endpoint(
    can_id=0x200,
    datatype="uint16",
    byte_offset=0,
    byte_order="big_endian",
    scale=1,
    offset=0,
    frame_format="standard",
    payload_length=8,
):
    return {
        "device": "motor_controller",
        "can_id": can_id,
        "frame_format": frame_format,
        "payload_length": payload_length,
        "signal": {
            "datatype": datatype,
            "byte_offset": byte_offset,
            "length": 1 if datatype == "uint8" else 2,
            "byte_order": byte_order,
            "scale": scale,
            "offset": offset,
        },
    }


def drain(bus: can.Bus, timeout=0.05) -> None:
    while bus.recv(timeout=timeout) is not None:
        pass


def recv_matching(bus: can.Bus, can_id: int, timeout=1.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = bus.recv(timeout=max(0.01, deadline - time.monotonic()))
        if msg is not None and msg.arbitration_id == can_id:
            return msg
    return None


def link_state() -> str:
    out = subprocess.run(
        ["ip", "-brief", "link", "show", CHANNEL],
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def main() -> int:
    adapter = None
    peer = None
    try:
        state = link_state()
        record(
            "SocketCAN interface available",
            "PASS" if "UP" in state and CHANNEL in state else "FAIL",
            state or "not found",
        )

        adapter = CANAdapter(make_config())
        connected = adapter.connect()
        record("adapter.connect", "PASS" if connected else "FAIL", f"connected={connected}")

        peer = can.Bus(
            interface="socketcan",
            channel=CHANNEL,
            receive_own_messages=True,
        )
        drain(peer)
        record("independent peer bus opened", "PASS", CHANNEL)

        # Receive/decode cases.
        cases = [
            (
                "uint16 big-endian",
                endpoint(),
                0x200,
                bytes([0x05, 0xDC, 0, 0, 0, 0, 0, 0]),
                False,
                1500,
            ),
            (
                "uint8",
                endpoint(datatype="uint8"),
                0x200,
                bytes([42, 0, 0, 0, 0, 0, 0, 0]),
                False,
                42,
            ),
            (
                "int16",
                endpoint(datatype="int16"),
                0x200,
                bytes([0xFF, 0xFE, 0, 0, 0, 0, 0, 0]),
                False,
                -2,
            ),
            (
                "little-endian uint16",
                endpoint(byte_order="little_endian"),
                0x200,
                bytes([0xDC, 0x05, 0, 0, 0, 0, 0, 0]),
                False,
                1500,
            ),
            (
                "byte offset 2",
                endpoint(byte_offset=2),
                0x200,
                bytes([0, 0, 0x05, 0xDC, 0, 0, 0, 0]),
                False,
                1500,
            ),
            (
                "extended identifier",
                endpoint(can_id=0x12345, frame_format="extended"),
                0x12345,
                bytes([0x00, 0x64, 0, 0, 0, 0, 0, 0]),
                True,
                100,
            ),
            (
                "scaling and offset",
                endpoint(scale=100, offset=5),
                0x200,
                bytes([0x09, 0xC4, 0, 0, 0, 0, 0, 0]),
                False,
                30.0,
            ),
        ]
        for name, ep, can_id, data, extended, expected in cases:
            peer.send(
                can.Message(
                    arbitration_id=can_id,
                    data=data,
                    is_extended_id=extended,
                )
            )
            value = adapter.read(ep, timeout=0.5)
            record(
                f"receive/decode {name}",
                "PASS" if value == expected else "FAIL",
                f"got={value} expected={expected}",
            )

        # Wrong identifiers are ignored.
        peer.send(
            can.Message(
                arbitration_id=0x201,
                data=bytes([0, 100, 0, 0, 0, 0, 0, 0]),
                is_extended_id=False,
            )
        )
        value = adapter.read(endpoint(), timeout=0.2)
        record(
            "wrong CAN ID ignored",
            "PASS" if value is None else "FAIL",
            f"got={value}",
        )

        # Remote frames are ignored.
        peer.send(
            can.Message(
                arbitration_id=0x200,
                is_remote_frame=True,
                dlc=8,
                is_extended_id=False,
            )
        )
        value = adapter.read(endpoint(), timeout=0.2)
        record(
            "remote frame ignored",
            "PASS" if value is None else "FAIL",
            f"got={value}",
        )

        # Short payload raises.
        peer.send(
            can.Message(
                arbitration_id=0x200,
                data=bytes([0x05]),
                is_extended_id=False,
            )
        )
        try:
            adapter.read(endpoint(), timeout=0.5)
            record("short payload rejected", "FAIL", "no exception")
        except CANAdapterError as exc:
            record("short payload rejected", "PASS", str(exc))

        # Write cases and independent receive.
        write_cases = [
            (
                "uint16 big-endian",
                endpoint(can_id=0x201),
                0x201,
                1500,
                bytes([0x05, 0xDC, 0, 0, 0, 0, 0, 0]),
                False,
            ),
            (
                "uint8",
                endpoint(can_id=0x201, datatype="uint8"),
                0x201,
                42,
                bytes([42, 0, 0, 0, 0, 0, 0, 0]),
                False,
            ),
            (
                "int16",
                endpoint(can_id=0x201, datatype="int16"),
                0x201,
                -2,
                bytes([0xFF, 0xFE, 0, 0, 0, 0, 0, 0]),
                False,
            ),
            (
                "little-endian uint16",
                endpoint(can_id=0x201, byte_order="little_endian"),
                0x201,
                1500,
                bytes([0xDC, 0x05, 0, 0, 0, 0, 0, 0]),
                False,
            ),
            (
                "byte offset 2",
                endpoint(can_id=0x201, byte_offset=2),
                0x201,
                1500,
                bytes([0, 0, 0x05, 0xDC, 0, 0, 0, 0]),
                False,
            ),
            (
                "extended identifier",
                endpoint(can_id=0x12345, frame_format="extended"),
                0x12345,
                100,
                bytes([0x00, 0x64, 0, 0, 0, 0, 0, 0]),
                True,
            ),
            (
                "scaling and offset",
                endpoint(can_id=0x201, scale=100, offset=5),
                0x201,
                30.0,
                bytes([0x09, 0xC4, 0, 0, 0, 0, 0, 0]),
                False,
            ),
        ]
        for name, ep, can_id, value, expected_data, extended in write_cases:
            drain(peer)
            adapter.write(ep, value)
            msg = recv_matching(peer, can_id)
            ok = (
                msg is not None
                and msg.data == expected_data
                and msg.is_extended_id == extended
            )
            record(
                f"write/encode {name}",
                "PASS" if ok else "FAIL",
                f"frame={None if msg is None else msg.data.hex()} expected={expected_data.hex()}",
            )

        # Reject invalid inputs.
        for name, ep, value, exc_type in (
            ("invalid standard CAN ID", endpoint(can_id=0x800), 100, ValueError),
            ("invalid extended CAN ID", endpoint(can_id=0x20000000, frame_format="extended"), 100, ValueError),
            ("unsupported datatype", endpoint(datatype="float"), 100, NotImplementedError),
            ("value outside uint16", endpoint(), 65536, ValueError),
            ("non-representable scaled value", endpoint(scale=10), 1.05, ValueError),
            ("invalid payload length", endpoint(payload_length=9), 100, ValueError),
        ):
            try:
                adapter.write(ep, value)
                record(f"{name} rejected", "FAIL", "no exception")
            except exc_type as exc:
                record(f"{name} rejected", "PASS", str(exc))

        try:
            adapter.read({"device": "unknown", **{k: v for k, v in endpoint().items() if k != "device"}})
            record("unknown device rejected", "FAIL", "no exception")
        except KeyError as exc:
            record("unknown device rejected", "PASS", str(exc))

        # Multi-signal clobbering demonstration.
        drain(peer)
        adapter.write(endpoint(can_id=0x202, byte_offset=0), 0x1111)
        msg1 = recv_matching(peer, 0x202)
        adapter.write(endpoint(can_id=0x202, byte_offset=2), 0x2222)
        msg2 = recv_matching(peer, 0x202)
        clobbered = (
            msg2 is not None
            and msg2.data[0:2] == b"\x00\x00"
            and msg1 is not None
            and msg1.data[0:2] == b"\x11\x11"
        )
        record(
            "multi-signal frame clobbering confirmed",
            "PASS" if clobbered else "FAIL",
            f"first={None if msg1 is None else msg1.data.hex()} second={None if msg2 is None else msg2.data.hex()}",
        )

        # Transmission failure: shut down the underlying adapter bus.
        adapter.buses["can_bus"].shutdown()
        try:
            adapter.write(endpoint(can_id=0x201), 1)
            record("transmission failure detected", "FAIL", "write succeeded")
        except Exception as exc:  # noqa: BLE001
            record(
                "transmission failure detected",
                "PASS",
                f"{type(exc).__name__}: {exc}",
            )
        record(
            "connection marked down after transmission failure",
            "PASS" if not adapter.is_connected("can_bus") else "FAIL",
            f"connected={adapter.is_connected('can_bus')}",
        )

        # Reconnect a fresh adapter and verify normal operation again.
        adapter.close()
        adapter = CANAdapter(make_config())
        record(
            "adapter reconnect",
            "PASS" if adapter.connect() else "FAIL",
            "connected",
        )
        drain(peer)
        adapter.write(endpoint(can_id=0x203), 777)
        msg = recv_matching(peer, 0x203)
        record(
            "write after reconnect",
            "PASS" if msg is not None and msg.data[:2] == b"\x03\x09" else "FAIL",
            f"frame={None if msg is None else msg.data.hex()}",
        )

        adapter.close()
        record(
            "adapter shutdown",
            "PASS" if not adapter.is_connected("can_bus") else "FAIL",
            "closed",
        )
        adapter = None

        # Confirm the peer bus still works after adapter shutdown.
        drain(peer)
        peer.send(can.Message(arbitration_id=0x300, data=bytes(8), is_extended_id=False))
        msg = recv_matching(peer, 0x300, timeout=0.5)
        record(
            "peer bus unaffected by adapter shutdown",
            "PASS" if msg is not None else "FAIL",
            f"received={msg is not None}",
        )

    except Exception as exc:  # noqa: BLE001
        record("harness aborted", "FAIL", f"{type(exc).__name__}: {exc}")
    finally:
        if adapter is not None:
            try:
                adapter.close()
            except Exception:
                pass
        if peer is not None:
            try:
                peer.shutdown()
            except Exception:
                pass

    print()
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUMMARY: {passed} passed, {failed} failed, {len(results)} total")
    (EVIDENCE / "07_can_results.json").write_text(json.dumps(results, indent=2) + "\n")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

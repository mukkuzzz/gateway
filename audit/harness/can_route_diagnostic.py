#!/usr/bin/env python3
"""Small diagnostic for CAN-origin route reception."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "audit" / "harness"))

import can  # noqa: E402

from adapters.bacnet_adapter import BACnetAdapter  # noqa: E402
from adapters.can_adapter import CANAdapter  # noqa: E402
from controlled_bacnet_sim import ControlledBACnetSimulator  # noqa: E402
from route_engine import RouteEngine  # noqa: E402


def endpoint():
    return {
        "device": "motor_controller",
        "can_id": 0x102,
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


def main() -> int:
    sim = ControlledBACnetSimulator("127.0.0.1/8:47818", 1011)
    sim.start()
    config = {
        "connections": {
            "can_bus": {"protocol": "can", "interface": "vcan0", "bitrate": 500000},
            "bacnet_network": {
                "protocol": "bacnet_ip",
                "local_address": "127.0.0.1/8:47819",
                "local_device_instance": 9011,
            },
        },
        "devices": {
            "motor_controller": {"connection": "can_bus"},
            "building_controller": {
                "connection": "bacnet_network",
                "device_instance": 1011,
                "remote_address": "127.0.0.1:47818",
            },
        },
        "routes": {
            "r3": {
                "direction": "one_way",
                "source": endpoint(),
                "destination": {
                    "device": "building_controller",
                    "object_type": "analog-value",
                    "object_instance": 2,
                    "property": "present-value",
                    "datatype": "real",
                    "scale": 1,
                    "offset": 0,
                },
            }
        },
    }
    can_adapter = CANAdapter(config)
    bacnet_adapter = BACnetAdapter(config, request_timeout=2.0)
    engine = RouteEngine(
        config,
        {"can": can_adapter, "bacnet_ip": bacnet_adapter},
        poll_interval=0.1,
        can_timeout=0.2,
    )
    engine.start()
    peer = can.Bus(interface="socketcan", channel="vcan0")

    seen = []
    stop = threading.Event()

    def sniff():
        bus = can.Bus(interface="socketcan", channel="vcan0")
        while not stop.is_set():
            msg = bus.recv(timeout=0.1)
            if msg is not None:
                seen.append((msg.arbitration_id, msg.data.hex()))
        bus.shutdown()

    thread = threading.Thread(target=sniff, daemon=True)
    thread.start()

    for i in range(10):
        peer.send(can.Message(arbitration_id=0x102, data=(900 + i).to_bytes(8, "big"), is_extended_id=False))
        time.sleep(0.2)

    time.sleep(1.0)
    print("last_values", {str(k): v for k, v in engine.last_values.items()})
    print("av2", sim.get_av(2))
    print("seen", json.dumps(seen[:50]))
    stop.set()
    thread.join(timeout=2)
    engine.stop()
    peer.shutdown()
    sim.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

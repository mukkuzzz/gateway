#!/usr/bin/env python3
"""Read-only configuration-validation audit for the gateway.

Loads the repository configuration, applies in-memory mutations, and records
whether validate_config accepts or rejects each case.  It never writes to the
repository configuration files.
"""

from __future__ import annotations

import copy
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from config_validator import (  # noqa: E402
    ConfigurationError,
    load_and_validate_config,
    validate_config,
)

BASE = load_and_validate_config(str(ROOT / "config" / "gateway.yaml"))

RESULTS: list[tuple[str, str, str, str]] = []


def run(name: str, mutate, expected: str) -> None:
    config = copy.deepcopy(BASE)
    try:
        mutate(config)
    except Exception as exc:  # mutation itself failed
        RESULTS.append((name, expected, "MUTATION-ERROR", repr(exc)))
        return

    try:
        validate_config(config)
        actual = "accepted"
        detail = ""
    except ConfigurationError as exc:
        actual = "rejected"
        detail = str(exc)
    except Exception as exc:  # noqa: BLE001
        actual = f"exception:{type(exc).__name__}"
        detail = str(exc)

    status = "PASS" if actual == expected or (expected == "rejected" and actual == "rejected") else "FAIL"
    if expected == "accepted" and actual == "accepted":
        status = "PASS"
    RESULTS.append((name, expected, actual, detail + ("" if status == "PASS" else f" [{status}]")))


def drop_section(name):
    def mutate(config):
        del config[name]
    return mutate


run("valid base configuration", lambda c: None, "accepted")

for section in ("connections", "devices", "routes", "logging", "monitoring"):
    run(f"missing section: {section}", drop_section(section), "rejected")

run(
    "unknown protocol",
    lambda c: c["connections"]["modbus_bus"].__setitem__("protocol", "modbus_tcp"),
    "rejected",
)
run(
    "unknown device in route",
    lambda c: c["routes"]["motor_speed"]["source"].__setitem__("device", "missing"),
    "rejected",
)
run(
    "same-protocol route (CAN -> CAN)",
    lambda c: (
        c["devices"].__setitem__("motor_controller_2", {"connection": "can_bus"}),
        c["routes"]["motor_speed"].__setitem__("direction", "one_way"),
        c["routes"]["motor_speed"].__setitem__("source", copy.deepcopy(c["routes"]["motor_speed"]["destination"])),
        c["routes"]["motor_speed"]["source"].__setitem__("device", "motor_controller_2"),
        c["routes"]["motor_speed"]["source"].__setitem__("can_id", 0x201),
    ),
    "rejected",
)
run(
    "one-way destination is read-only Modbus input register",
    lambda c: (
        c["routes"]["room_temperature"].__setitem__("direction", "one_way"),
        c["routes"]["room_temperature"]["destination"].__setitem__("register_type", "input_register"),
    ),
    "rejected",
)
run(
    "bidirectional source cannot be written (Modbus input register)",
    lambda c: c["routes"]["motor_speed"]["source"].__setitem__("register_type", "input_register"),
    "rejected",
)
run(
    "invalid standard CAN ID",
    lambda c: c["routes"]["motor_speed"]["destination"].__setitem__("can_id", 0x800),
    "rejected",
)
run(
    "invalid CAN payload length",
    lambda c: c["routes"]["motor_speed"]["destination"].__setitem__("payload_length", 9),
    "rejected",
)
run(
    "CAN signal exceeds payload",
    lambda c: c["routes"]["motor_speed"]["destination"]["signal"].update({"byte_offset": 7, "length": 2}),
    "rejected",
)
run(
    "invalid BACnet object type",
    lambda c: c["routes"]["room_temperature"]["source"].__setitem__("object_type", "binary-input"),
    "rejected",
)
run(
    "zero scale",
    lambda c: c["routes"]["room_temperature"]["destination"].__setitem__("scale", 0),
    "rejected",
)
run(
    "non-numeric scale",
    lambda c: c["routes"]["room_temperature"]["destination"].__setitem__("scale", "100"),
    "rejected",
)
run(
    "NaN scale (adapter rejects later)",
    lambda c: c["routes"]["room_temperature"]["destination"].__setitem__("scale", math.nan),
    "rejected",
)
run(
    "infinite scale (adapter rejects later)",
    lambda c: c["routes"]["room_temperature"]["destination"].__setitem__("scale", math.inf),
    "rejected",
)
run(
    "Modbus uint32 accepted by validator (adapter unsupported)",
    lambda c: c["routes"]["motor_speed"]["source"].__setitem__("datatype", "uint32"),
    "rejected",
)
run(
    "Modbus float accepted by validator (adapter unsupported)",
    lambda c: c["routes"]["room_temperature"]["destination"].__setitem__("datatype", "float"),
    "rejected",
)
run(
    "CAN signal length inconsistent with datatype",
    lambda c: c["routes"]["motor_speed"]["destination"]["signal"].update({"datatype": "uint16", "length": 8, "byte_offset": 0}),
    "rejected",
)
run(
    "duplicate destination mapping across routes",
    lambda c: c["routes"].__setitem__(
        "duplicate_destination",
        {
            "direction": "one_way",
            "source": copy.deepcopy(c["routes"]["room_temperature"]["source"]),
            "destination": copy.deepcopy(c["routes"]["motor_speed"]["destination"]),
        },
    ),
    "rejected",
)
run(
    "routes section is a list",
    lambda c: c.__setitem__("routes", []),
    "rejected",
)
run(
    "connections section is a list",
    lambda c: c.__setitem__("connections", []),
    "rejected",
)
run(
    "logging missing level",
    lambda c: c["logging"].pop("level"),
    "rejected",
)
run(
    "monitoring stale_after_ms zero",
    lambda c: c["monitoring"].__setitem__("stale_after_ms", 0),
    "rejected",
)

width_name = max(len(r[0]) for r in RESULTS) + 2
print(f"{'CASE':<{width_name}} {'EXPECTED':<10} {'ACTUAL':<24} DETAIL")
print("-" * (width_name + 70))
for name, expected, actual, detail in RESULTS:
    print(f"{name:<{width_name}} {expected:<10} {actual:<24} {detail}")

failures = [r for r in RESULTS if r[0] not in {"valid base configuration"} and r[2] != r[1]]
# Cases where we deliberately expected rejection are listed above; a PASS means
# the validator matched the security/consistency expectation.
status = "PASS" if all(
    (r[1] == "accepted" and r[2] == "accepted")
    or (r[1] == "rejected" and r[2] == "rejected")
    for r in RESULTS
) else "GAPS-FOUND"
print()
print(f"RESULT: {status} ({len(RESULTS)} cases)")

"""Unit tests for the live-only Gateway HMI service (standard-library unittest).

These tests exercise configuration loading, route metadata, truthful snapshot
semantics, event parsing and the single-owner runtime lifecycle.  They do not
touch physical devices; no test starts a real adapter or claims hardware
verification.
"""

from __future__ import annotations

import logging
import threading
import unittest
from pathlib import Path

from config_validator import load_and_validate_config
from hmi.service.events import EventLog, parse_record
from hmi.service.routes import build_route_definitions
from hmi.service.runtime import (
    GatewayRuntime,
    RuntimeConflict,
    RuntimeNotRunning,
    reject_virtual_can,
)
from hmi.service.snapshot import SnapshotStore
from hmi.service.transport import bacnet_info, can_info, modbus_info

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "gateway.yaml"

T0 = "2026-01-01T00:00:00.000Z"
T1 = "2026-01-01T00:00:01.000Z"
T2 = "2026-01-01T00:00:02.000Z"
T3 = "2026-01-01T00:00:03.000Z"


def live_config():
    return load_and_validate_config(str(CONFIG_PATH))


def make_definitions(config=None):
    config = config or live_config()
    return config, build_route_definitions(config)


def make_store():
    config, definitions = make_definitions()
    return SnapshotStore(
        config,
        definitions,
        transport={
            "modbus": modbus_info("/dev/ttyUSB0"),
            "bacnet": bacnet_info("192.168.1.100/24:47808"),
            "can": can_info("can0"),
        },
        config_meta={"name": "gateway.yaml", "path": str(CONFIG_PATH)},
    )


def route_in(snapshot, route_id):
    for route in snapshot["routes"]:
        if route["id"] == route_id:
            return route
    raise AssertionError(f"route missing from snapshot: {route_id}")


class SnapshotVerificationTests(unittest.TestCase):
    def test_source_change_alone_is_never_a_pass(self):
        store = make_store()
        store.note_source("motor_speed", "source", 25, timestamp=T0)

        route = route_in(store.snapshot(), "motor_speed")

        self.assertEqual(route["status"], "observed")
        self.assertEqual(route["verification"], "none")
        self.assertFalse(route["pass"])

    def test_forward_without_readback_is_unavailable_not_pass(self):
        store = make_store()
        store.note_forwarded(
            "motor_speed", "source->destination", 25, timestamp=T1
        )

        route = route_in(store.snapshot(), "motor_speed")

        self.assertEqual(route["status"], "forwarded")
        self.assertEqual(route["verification"], "unavailable")
        self.assertFalse(route["pass"])

    def test_stale_readback_is_pending_not_pass(self):
        store = make_store()
        store.note_forwarded(
            "motor_speed", "source->destination", 25, timestamp=T1
        )
        store.note_readback(
            "motor_speed",
            "destination",
            value=25,
            timestamp=T0,
            source="independent test readback",
            independent=True,
        )

        route = route_in(store.snapshot(), "motor_speed")

        self.assertEqual(route["verification"], "pending")
        self.assertEqual(route["status"], "forwarded")
        self.assertFalse(route["pass"])

    def test_non_independent_readback_never_verifies(self):
        store = make_store()
        store.note_forwarded(
            "motor_speed", "source->destination", 25, timestamp=T1
        )
        store.note_readback(
            "motor_speed",
            "destination",
            value=25,
            timestamp=T2,
            source="production read",
            independent=False,
        )

        route = route_in(store.snapshot(), "motor_speed")

        self.assertEqual(route["verification"], "unavailable")
        self.assertFalse(route["pass"])

    def test_matching_newer_independent_readback_verifies(self):
        store = make_store()
        store.note_forwarded(
            "motor_speed", "source->destination", 25, timestamp=T1
        )
        store.note_readback(
            "motor_speed",
            "destination",
            value=25,
            timestamp=T2,
            source="independent test readback",
            independent=True,
        )

        route = route_in(store.snapshot(), "motor_speed")

        self.assertEqual(route["verification"], "verified")
        self.assertEqual(route["status"], "verified")
        self.assertTrue(route["pass"])
        self.assertEqual(route["readback"]["active_side"], "destination")

    def test_mismatched_readback_is_not_a_pass(self):
        store = make_store()
        store.note_forwarded(
            "motor_speed", "source->destination", 25, timestamp=T1
        )
        store.note_readback(
            "motor_speed",
            "destination",
            value=99,
            timestamp=T2,
            source="independent test readback",
            independent=True,
        )

        route = route_in(store.snapshot(), "motor_speed")

        self.assertEqual(route["verification"], "mismatch")
        self.assertEqual(route["status"], "mismatch")
        self.assertFalse(route["pass"])

    def test_latest_write_failure_is_reported_as_failed(self):
        store = make_store()
        store.note_forwarded(
            "room_temperature", "source->destination", 25.5, timestamp=T1
        )
        store.note_readback(
            "room_temperature",
            "destination",
            value=25.5,
            timestamp=T2,
            source="independent test readback",
            independent=True,
        )
        store.note_failure(
            "room_temperature",
            "source->destination",
            "write error",
            timestamp=T3,
        )

        route = route_in(store.snapshot(), "room_temperature")

        self.assertEqual(route["status"], "failed")
        self.assertEqual(route["verification"], "failed")
        self.assertFalse(route["pass"])
        self.assertIn("write error", route["last_error"])

    def test_reverse_direction_verifies_source_side(self):
        store = make_store()
        store.note_forwarded(
            "motor_speed", "destination->source", 505, timestamp=T1
        )
        store.note_readback(
            "motor_speed",
            "source",
            value=505,
            timestamp=T2,
            source="production Modbus read",
            independent=True,
        )

        route = route_in(store.snapshot(), "motor_speed")

        self.assertEqual(route["active_direction"], "destination->source")
        self.assertTrue(route["active_pairing"].startswith("CAN"))
        self.assertEqual(route["readback"]["active_side"], "source")
        self.assertEqual(route["verification"], "verified")

    def test_active_destination_prefers_independent_readback(self):
        store = make_store()
        store.note_source("motor_speed", "source", 505, timestamp=T0)
        store.note_source("motor_speed", "destination", 500, timestamp=T0)
        store.note_forwarded(
            "motor_speed", "source->destination", 505, timestamp=T1
        )
        store.note_readback(
            "motor_speed",
            "destination",
            value=505,
            timestamp=T2,
            source="independent test readback",
            independent=True,
        )

        route = route_in(store.snapshot(), "motor_speed")

        self.assertEqual(route["verification"], "verified")
        self.assertEqual(route["destination_value"], 505)
        self.assertEqual(route["destination_value_source"], "readback")
        self.assertEqual(route["source_value"], 505)
        self.assertEqual(route["source_value_source"], "engine")

    def test_destination_value_falls_back_to_readback_with_origin(self):
        store = make_store()
        store.note_source("room_temperature", "source", 25.5, timestamp=T0)
        store.note_forwarded(
            "room_temperature", "source->destination", 25.5, timestamp=T1
        )
        store.note_readback(
            "room_temperature",
            "destination",
            value=25.5,
            timestamp=T2,
            source="independent test readback",
            independent=True,
        )

        route = route_in(store.snapshot(), "room_temperature")

        self.assertEqual(route["source_value_source"], "engine")
        self.assertEqual(route["destination_value"], 25.5)
        self.assertEqual(route["destination_value_source"], "readback")
        self.assertEqual(route["destination_timestamp"], T2)

    def test_snapshot_exposes_the_active_config_filename(self):
        snapshot = make_store().snapshot()

        self.assertEqual(snapshot["config"]["name"], "gateway.yaml")
        self.assertEqual(snapshot["service"]["mode"], "live")


class EventParsingTests(unittest.TestCase):
    @staticmethod
    def record(message, name="route_engine", level=logging.INFO):
        return logging.LogRecord(
            name,
            level,
            __file__,
            1,
            message,
            (),
            None,
        )

    def test_forwarded_record_requires_the_exact_production_message(self):
        parsed = parse_record(
            self.record(
                "Forwarded route=motor_speed "
                "source->destination value=25.5"
            )
        )

        self.assertEqual(parsed["kind"], "forwarded")
        self.assertEqual(parsed["level"], "success")
        self.assertEqual(parsed["direction"], "source->destination")
        self.assertEqual(parsed["value"], 25.5)

    def test_write_failed_record(self):
        parsed = parse_record(
            self.record(
                "Write failed: route=room_temperature "
                "destination=destination",
                level=logging.ERROR,
            )
        )

        self.assertEqual(parsed["kind"], "write_failed")
        self.assertEqual(parsed["side"], "source")
        self.assertEqual(parsed["destination_side"], "destination")
        self.assertEqual(parsed["level"], "error")

    def test_read_and_connection_records(self):
        read = parse_record(
            self.record(
                "Read failed: route=motor_speed side=source",
                level=logging.WARNING,
            )
        )
        connected = parse_record(
            self.record("Connected: modbus_bus (modbus_rtu)")
        )
        engine = parse_record(
            self.record("Route engine started with 4 workers")
        )

        self.assertEqual(read["kind"], "read_failed")
        self.assertEqual(connected["kind"], "connected")
        self.assertEqual(connected["protocol"], "modbus_rtu")
        self.assertEqual(engine["kind"], "engine_started")
        self.assertEqual(engine["workers"], 4)

    def test_unrelated_and_hmi_records_are_ignored(self):
        self.assertIsNone(
            parse_record(self.record("ordinary info message", name="other"))
        )
        self.assertIsNone(
            parse_record(self.record("hmi internal message", name="hmi.server"))
        )

        warning = parse_record(
            self.record(
                "a warning from another logger",
                name="other",
                level=logging.WARNING,
            )
        )
        self.assertEqual(warning["kind"], "system")

    def test_event_log_is_bounded_and_newest_first(self):
        log = EventLog(limit=3)
        for index in range(5):
            log.add(level="info", category="test", message=f"event {index}")

        events = log.recent(10)

        self.assertEqual(len(log), 3)
        self.assertEqual(
            [event["message"] for event in events],
            ["event 4", "event 3", "event 2"],
        )
        self.assertGreater(events[0]["seq"], events[1]["seq"])


class TransportDescriptionTests(unittest.TestCase):
    def test_can_is_described_as_socketcan_without_overclaiming(self):
        info = can_info("can0")

        self.assertEqual(info["mode"], "socketcan")
        self.assertEqual(info["channel"], "can0")
        self.assertFalse(info["simulated"])
        self.assertFalse(info["end_to_end_verified"])
        self.assertIn("SocketCAN/can0", info["label"])

    def test_modbus_and_bacnet_are_never_marked_simulated(self):
        modbus = modbus_info("/dev/ttyUSB0")
        bacnet = bacnet_info("192.168.1.100/24:47808")

        self.assertEqual(modbus["mode"], "serial")
        self.assertFalse(modbus["simulated"])
        self.assertEqual(bacnet["mode"], "network")
        self.assertFalse(bacnet["simulated"])

    def test_virtual_can_configuration_is_rejected(self):
        config = {
            "connections": {
                "can_bus": {
                    "protocol": "can",
                    "interface": "vcan0",
                }
            }
        }

        with self.assertRaises(ValueError):
            reject_virtual_can(config)


class RouteMetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config, definitions = make_definitions()
        cls.definitions = {item["id"]: item for item in definitions}

    def test_routes_come_from_the_authoritative_config(self):
        self.assertEqual(set(self.definitions), set(self.config["routes"]))
        self.assertEqual(
            set(self.definitions),
            {"motor_speed", "room_temperature"},
        )

    def test_pairings_and_directions(self):
        self.assertEqual(
            self.definitions["motor_speed"]["pairing"],
            "Modbus RTU ↔ CAN",
        )
        self.assertEqual(
            self.definitions["room_temperature"]["pairing"],
            "BACnet/IP ↔ Modbus RTU",
        )
        self.assertEqual(
            self.definitions["motor_speed"]["direction"],
            "bidirectional",
        )

    def test_controls_use_real_writable_endpoints(self):
        motor = {
            control["side"]: control
            for control in self.definitions["motor_speed"]["controls"]
        }
        room = {
            control["side"]: control
            for control in self.definitions["room_temperature"]["controls"]
        }

        self.assertEqual(motor["source"]["kind"], "modbus_write")
        self.assertEqual(motor["source"]["label"], "Modbus HR100")
        self.assertEqual(motor["destination"]["kind"], "can_frame")
        self.assertEqual(motor["destination"]["label"], "CAN 0x200")
        self.assertEqual(room["source"]["kind"], "bacnet_write")
        self.assertEqual(room["source"]["label"], "BACnet AV1")
        self.assertEqual(room["destination"]["kind"], "modbus_write")
        self.assertEqual(room["destination"]["label"], "Modbus HR101")

    def test_conversion_metadata_matches_the_config(self):
        room = self.definitions["room_temperature"]

        self.assertIn("×100", room["conversion"]["destination"])
        self.assertIn("→", room["conversion"]["summary"])


class _FakeEngine:
    def __init__(self):
        self.state_lock = threading.RLock()
        self.last_values = {}
        self.threads = [object(), object()]
        self.started = False

    def start(self):
        self.started = True
        return True


class _FakeAdapter:
    def __init__(self, protocol):
        self.protocol = protocol
        self.writes = []

    def is_connected(self, name):
        return True

    def read(self, endpoint):
        return 1.0

    def write(self, endpoint, value):
        self.writes.append(value)


class _FakeGateway:
    def __init__(self):
        self.engine = _FakeEngine()
        self.adapters = {
            "modbus_rtu": _FakeAdapter("modbus_rtu"),
            "bacnet_ip": _FakeAdapter("bacnet_ip"),
            "can": _FakeAdapter("can"),
        }
        self.stopped = False

    def stop(self):
        self.stopped = True


class RuntimeLifecycleTests(unittest.TestCase):
    def test_single_gateway_lifecycle_and_conflict(self):
        created = []

        def gateway_factory(config_path):
            gateway = _FakeGateway()
            created.append(gateway)
            return gateway

        runtime = GatewayRuntime(
            config_path=str(CONFIG_PATH),
            gateway_factory=gateway_factory,
        )

        try:
            snapshot = runtime.start()

            self.assertEqual(snapshot["gateway"]["state"], "running")
            self.assertEqual(snapshot["gateway"]["workers"], 2)
            self.assertEqual(len(created), 1)
            self.assertTrue(created[0].engine.started)

            with self.assertRaises(RuntimeConflict):
                runtime.start()

            self.assertEqual(len(created), 1)

            result = runtime.source("motor_speed", "destination", 30.0)
            self.assertEqual(result["route"], "motor_speed")
            self.assertEqual(created[0].adapters["can"].writes, [30.0])

            with self.assertRaises(ValueError):
                runtime.source("motor_speed", "source", 70000.0)

            stopped = runtime.stop()
            self.assertEqual(stopped["gateway"]["state"], "stopped")
            self.assertTrue(created[0].stopped)

            with self.assertRaises(RuntimeNotRunning):
                runtime.source("motor_speed", "destination", 31.0)

            self.assertEqual(
                runtime.stop()["gateway"]["state"],
                "stopped",
            )
        finally:
            runtime.close()

    def test_config_path_is_required(self):
        with self.assertRaises(ValueError):
            GatewayRuntime(config_path="")

    def test_missing_config_is_rejected(self):
        with self.assertRaises(FileNotFoundError):
            GatewayRuntime(config_path="/nonexistent/gateway.yaml")


if __name__ == "__main__":
    unittest.main()

"""Unit tests for the Gateway HMI service (standard-library unittest)."""

from __future__ import annotations

import logging
import threading
import unittest

from hmi.service.events import EventLog, parse_record
from hmi.service.routes import (
    DEMO_ROUTE_ORDER,
    build_route_definitions,
)
from hmi.service.snapshot import SnapshotStore
from hmi.service.transport import (
    can_info,
    can_label,
    detect_can_transport,
    bacnet_info,
    modbus_info,
)
from hmi.service.runtime import (
    GatewayRuntime,
    RuntimeConflict,
    RuntimeNotRunning,
)


T0 = "2026-01-01T00:00:00.000Z"
T1 = "2026-01-01T00:00:01.000Z"
T2 = "2026-01-01T00:00:02.000Z"
T3 = "2026-01-01T00:00:03.000Z"


def demo_config():
    from hmi.service.demo import build_demo_config

    return build_demo_config("vcan0")


def demo_definitions(config=None):
    config = config or demo_config()
    return config, build_route_definitions(
        config,
        DEMO_ROUTE_ORDER,
        demo=True,
    )


def make_store():
    config, definitions = demo_definitions()
    return SnapshotStore(
        config,
        definitions,
        mode="demo",
        transport={
            "modbus": modbus_info(True, "/tmp/fake-sim"),
            "bacnet": bacnet_info(True, "127.0.0.1/8:47808"),
            "can": can_info("socketcan", "vcan0"),
        },
    )


def route_in(snapshot, route_id):
    for route in snapshot["routes"]:
        if route["id"] == route_id:
            return route
    raise AssertionError(f"route missing from snapshot: {route_id}")


class SnapshotVerificationTests(unittest.TestCase):
    def test_source_change_alone_is_never_a_pass(self):
        store = make_store()
        store.note_source(
            "r1_bacnet_temp_to_modbus",
            "source",
            25.5,
            timestamp=T0,
        )

        route = route_in(store.snapshot(), "r1_bacnet_temp_to_modbus")

        self.assertEqual(route["status"], "observed")
        self.assertEqual(route["verification"], "none")
        self.assertFalse(route["pass"])

    def test_forward_without_readback_is_unavailable_not_pass(self):
        store = make_store()
        store.note_forwarded(
            "r1_bacnet_temp_to_modbus",
            "source->destination",
            25.5,
            timestamp=T1,
        )

        route = route_in(store.snapshot(), "r1_bacnet_temp_to_modbus")

        self.assertEqual(route["status"], "forwarded")
        self.assertEqual(route["verification"], "unavailable")
        self.assertFalse(route["pass"])

    def test_stale_readback_is_pending_not_pass(self):
        store = make_store()
        store.note_forwarded(
            "r1_bacnet_temp_to_modbus",
            "source->destination",
            25.5,
            timestamp=T1,
        )
        store.note_readback(
            "r1_bacnet_temp_to_modbus",
            "destination",
            value=25.5,
            timestamp=T0,
            source="independent test readback",
            independent=True,
        )

        route = route_in(store.snapshot(), "r1_bacnet_temp_to_modbus")

        self.assertEqual(route["verification"], "pending")
        self.assertEqual(route["status"], "forwarded")
        self.assertFalse(route["pass"])

    def test_non_independent_readback_never_verifies(self):
        store = make_store()
        store.note_forwarded(
            "r1_bacnet_temp_to_modbus",
            "source->destination",
            25.5,
            timestamp=T1,
        )
        store.note_readback(
            "r1_bacnet_temp_to_modbus",
            "destination",
            value=25.5,
            timestamp=T2,
            source="production read",
            independent=False,
        )

        route = route_in(store.snapshot(), "r1_bacnet_temp_to_modbus")

        self.assertEqual(route["verification"], "unavailable")
        self.assertFalse(route["pass"])

    def test_matching_newer_independent_readback_verifies(self):
        store = make_store()
        store.note_forwarded(
            "r1_bacnet_temp_to_modbus",
            "source->destination",
            25.5,
            timestamp=T1,
        )
        store.note_readback(
            "r1_bacnet_temp_to_modbus",
            "destination",
            value=25.5,
            timestamp=T2,
            source="independent test readback",
            independent=True,
        )

        route = route_in(store.snapshot(), "r1_bacnet_temp_to_modbus")

        self.assertEqual(route["verification"], "verified")
        self.assertEqual(route["status"], "verified")
        self.assertTrue(route["pass"])
        self.assertEqual(route["readback"]["active_side"], "destination")

    def test_mismatched_readback_is_not_a_pass(self):
        store = make_store()
        store.note_forwarded(
            "r1_bacnet_temp_to_modbus",
            "source->destination",
            25.5,
            timestamp=T1,
        )
        store.note_readback(
            "r1_bacnet_temp_to_modbus",
            "destination",
            value=99.0,
            timestamp=T2,
            source="independent test readback",
            independent=True,
        )

        route = route_in(store.snapshot(), "r1_bacnet_temp_to_modbus")

        self.assertEqual(route["verification"], "mismatch")
        self.assertEqual(route["status"], "mismatch")
        self.assertFalse(route["pass"])

    def test_latest_write_failure_is_reported_as_failed(self):
        store = make_store()
        store.note_forwarded(
            "r1_bacnet_temp_to_modbus",
            "source->destination",
            25.5,
            timestamp=T1,
        )
        store.note_readback(
            "r1_bacnet_temp_to_modbus",
            "destination",
            value=25.5,
            timestamp=T2,
            source="independent test readback",
            independent=True,
        )
        store.note_failure(
            "r1_bacnet_temp_to_modbus",
            "source->destination",
            "simulated write error",
            timestamp=T3,
        )

        route = route_in(store.snapshot(), "r1_bacnet_temp_to_modbus")

        self.assertEqual(route["status"], "failed")
        self.assertEqual(route["verification"], "failed")
        self.assertFalse(route["pass"])
        self.assertIn("simulated write error", route["last_error"])

    def test_reverse_r5_verifies_source_side(self):
        store = make_store()
        store.note_forwarded(
            "r5_bidirectional_modbus_can",
            "destination->source",
            505,
            timestamp=T1,
        )
        store.note_readback(
            "r5_bidirectional_modbus_can",
            "source",
            value=505,
            timestamp=T2,
            source="production Modbus read",
            independent=True,
        )

        route = route_in(store.snapshot(), "r5_bidirectional_modbus_can")

        self.assertEqual(route["active_direction"], "destination->source")
        self.assertTrue(route["active_pairing"].startswith("CAN"))
        self.assertEqual(route["readback"]["active_side"], "source")
        self.assertEqual(route["verification"], "verified")

    def test_active_destination_prefers_independent_readback(self):
        store = make_store()
        store.note_source(
            "r5_bidirectional_modbus_can",
            "source",
            505,
            timestamp=T0,
        )
        store.note_source(
            "r5_bidirectional_modbus_can",
            "destination",
            500,
            timestamp=T0,
        )
        store.note_forwarded(
            "r5_bidirectional_modbus_can",
            "source->destination",
            505,
            timestamp=T1,
        )
        store.note_readback(
            "r5_bidirectional_modbus_can",
            "destination",
            value=505,
            timestamp=T2,
            source="independent test readback",
            independent=True,
        )

        route = route_in(store.snapshot(), "r5_bidirectional_modbus_can")

        self.assertEqual(route["verification"], "verified")
        self.assertEqual(route["destination_value"], 505)
        self.assertEqual(route["destination_value_source"], "readback")
        self.assertEqual(route["source_value"], 505)
        self.assertEqual(route["source_value_source"], "engine")

    def test_destination_value_falls_back_to_readback_with_origin(self):
        store = make_store()
        store.note_source(
            "r1_bacnet_temp_to_modbus",
            "source",
            25.5,
            timestamp=T0,
        )
        store.note_forwarded(
            "r1_bacnet_temp_to_modbus",
            "source->destination",
            25.5,
            timestamp=T1,
        )
        store.note_readback(
            "r1_bacnet_temp_to_modbus",
            "destination",
            value=25.5,
            timestamp=T2,
            source="independent test readback",
            independent=True,
        )

        route = route_in(store.snapshot(), "r1_bacnet_temp_to_modbus")

        self.assertEqual(route["source_value_source"], "engine")
        self.assertEqual(route["destination_value"], 25.5)
        self.assertEqual(route["destination_value_source"], "readback")
        self.assertEqual(route["destination_timestamp"], T2)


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
                "Forwarded route=r1_bacnet_temp_to_modbus "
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
                "Write failed: route=r2_modbus_pressure_to_can "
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
                "Read failed: route=r3_can_speed_to_bacnet side=source",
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
        self.assertEqual([event["message"] for event in events],
                         ["event 4", "event 3", "event 2"])
        self.assertGreater(events[0]["seq"], events[1]["seq"])


class TransportLabelTests(unittest.TestCase):
    def test_socketcan_vcan_label_is_explicit(self):
        label = can_label("socketcan", "vcan0")
        info = can_info("socketcan", "vcan0")

        self.assertIn("SocketCAN/vcan0", label)
        self.assertIn("real vcan integration", label)
        self.assertTrue(info["socketcan_tested"])
        self.assertTrue(info["verified"])
        self.assertFalse(info["physical"])

    def test_virtual_can_is_labelled_as_fallback(self):
        label = can_label("virtual", "gateway-hmi-virtual")
        info = can_info("virtual", "gateway-hmi-virtual")

        self.assertIn("python-can virtual", label)
        self.assertIn("fallback", label)
        self.assertIn("SocketCAN/vcan NOT tested", label)
        self.assertFalse(info["socketcan_tested"])
        self.assertFalse(info["physical"])

    def test_physical_can_is_not_claimed_as_validated(self):
        label = can_label("socketcan", "can0")
        info = can_info("socketcan", "can0")

        self.assertIn("physical CAN", label)
        self.assertIn("not independently verified", label)
        self.assertTrue(info["physical"])
        self.assertFalse(info["verified"])

    def test_modbus_and_bacnet_simulated_labels(self):
        self.assertIn(
            "Simulated Modbus RTU",
            modbus_info(True, "/tmp/pty")["label"],
        )
        self.assertIn(
            "Simulated BACnet/IP",
            bacnet_info(True, "127.0.0.1/8:47808")["label"],
        )
        self.assertFalse(modbus_info(True, "/tmp/pty")["physical"])
        self.assertFalse(bacnet_info(True, "127.0.0.1/8:47808")["physical"])

    def test_invalid_can_transport_is_rejected(self):
        with self.assertRaises(ValueError):
            detect_can_transport("definitely-not-a-transport")


class RouteMetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config, definitions = demo_definitions()
        cls.config = config
        cls.definitions = {item["id"]: item for item in definitions}

    def test_six_directed_routes_and_pairings(self):
        self.assertEqual(len(self.definitions), 6)
        self.assertEqual(
            self.definitions["r1_bacnet_temp_to_modbus"]["pairing"],
            "BACnet → Modbus",
        )
        self.assertEqual(
            self.definitions["r5_bidirectional_modbus_can"]["pairing"],
            "CAN ↔ Modbus",
        )
        self.assertEqual(
            self.definitions["r7_bacnet_to_can"]["pairing"],
            "BACnet → CAN",
        )
        self.assertEqual(
            self.definitions["r5_bidirectional_modbus_can"]["direction"],
            "bidirectional",
        )

    def test_one_way_routes_expose_only_the_source_control(self):
        for route_id, definition in self.definitions.items():
            if definition["direction"] == "bidirectional":
                continue

            controls = definition["controls"]
            self.assertEqual(len(controls), 1, route_id)
            self.assertEqual(controls[0]["side"], "source", route_id)

    def test_r5_exposes_both_sides(self):
        controls = self.definitions["r5_bidirectional_modbus_can"]["controls"]
        by_side = {control["side"]: control for control in controls}

        self.assertEqual(set(by_side), {"source", "destination"})
        self.assertEqual(by_side["source"]["kind"], "modbus_write")
        self.assertEqual(by_side["destination"]["kind"], "can_frame")
        self.assertEqual(by_side["destination"]["label"], "CAN 0x200")

    def test_control_labels_are_truthful(self):
        r1 = self.definitions["r1_bacnet_temp_to_modbus"]["controls"][0]
        r6 = self.definitions["r6_modbus_to_bacnet"]["controls"][0]
        r3 = self.definitions["r3_can_speed_to_bacnet"]["controls"][0]

        self.assertEqual(r1["kind"], "simulator_analog_input")
        self.assertIn("Simulated BACnet AI", r1["label"])
        self.assertEqual(r6["kind"], "modbus_write")
        self.assertEqual(r6["label"], "Modbus HR2")
        self.assertEqual(r3["kind"], "can_frame")
        self.assertEqual(r3["label"], "CAN 0x102")

    def test_conversion_metadata_matches_the_demo_config(self):
        r6 = self.definitions["r6_modbus_to_bacnet"]
        r7 = self.definitions["r7_bacnet_to_can"]

        self.assertIn("×100", r6["conversion"]["source"])
        self.assertIn("×100", r7["conversion"]["destination"])
        self.assertIn("→", r6["conversion"]["summary"])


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
    def is_connected(self, name):
        return True


class _FakeGateway:
    def __init__(self):
        self.engine = _FakeEngine()
        self.adapters = {
            "modbus_rtu": _FakeAdapter(),
            "bacnet_ip": _FakeAdapter(),
            "can": _FakeAdapter(),
        }
        self.stopped = False

    def stop(self):
        self.stopped = True


class _FakeDemo:
    def __init__(self, config, can_transport):
        self.config = config
        self.can_transport = can_transport
        self.gateway = None
        self.injected = []
        self.stopped = False
        self.started = False

    def start(self):
        self.started = True
        return "/tmp/gateway-hmi/fake-demo.yaml"

    def configure_gateway(self, gateway):
        self.gateway = gateway

    def after_engine_start(self):
        pass

    def stop(self):
        self.stopped = True

    def inject(self, definition, side, value):
        self.injected.append((definition["id"], side, value))

    def readback(self, definition, side, gateway):
        from hmi.service.events import utc_timestamp

        return {
            "value": 1.0,
            "timestamp": utc_timestamp(),
            "source": "fake independent readback",
            "independent_raw": 1.0,
            "independent": True,
        }


class RuntimeLifecycleTests(unittest.TestCase):
    def test_single_gateway_lifecycle_and_conflict(self):
        created = {"gateways": [], "demos": []}

        def demo_factory(config, can_transport):
            demo = _FakeDemo(config, can_transport)
            created["demos"].append(demo)
            return demo

        def gateway_factory(config_path):
            gateway = _FakeGateway()
            created["gateways"].append(gateway)
            return gateway

        runtime = GatewayRuntime(
            mode="demo",
            can_transport="virtual",
            demo_factory=demo_factory,
            gateway_factory=gateway_factory,
        )

        try:
            snapshot = runtime.start()

            self.assertEqual(snapshot["gateway"]["state"], "running")
            self.assertEqual(snapshot["gateway"]["workers"], 2)
            self.assertEqual(len(created["gateways"]), 1)
            self.assertEqual(len(created["demos"]), 1)
            self.assertTrue(created["demos"][0].started)
            self.assertTrue(created["gateways"][0].engine.started)

            with self.assertRaises(RuntimeConflict):
                runtime.start()

            self.assertEqual(len(created["gateways"]), 1)

            result = runtime.source(
                "r1_bacnet_temp_to_modbus",
                "source",
                30.0,
            )
            self.assertEqual(result["route"], "R1")
            self.assertEqual(
                created["demos"][0].injected,
                [("r1_bacnet_temp_to_modbus", "source", 30.0)],
            )

            with self.assertRaises(ValueError):
                runtime.source(
                    "r6_modbus_to_bacnet",
                    "source",
                    70000.0,
                )

            stopped = runtime.stop()
            self.assertEqual(stopped["gateway"]["state"], "stopped")
            self.assertTrue(created["gateways"][0].stopped)
            self.assertTrue(created["demos"][0].stopped)

            with self.assertRaises(RuntimeNotRunning):
                runtime.source(
                    "r1_bacnet_temp_to_modbus",
                    "source",
                    31.0,
                )

            # Stopping an already stopped runtime is a no-op snapshot.
            self.assertEqual(
                runtime.stop()["gateway"]["state"],
                "stopped",
            )
        finally:
            runtime.close()

    def test_unknown_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            GatewayRuntime(mode="not-a-mode")


if __name__ == "__main__":
    unittest.main()

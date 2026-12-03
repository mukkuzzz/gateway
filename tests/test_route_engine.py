
import unittest
from unittest.mock import MagicMock

from route_engine import RouteEngine
from unittest.mock import MagicMock, patch


def make_config(direction="one_way"):
    return {
        "connections": {
            "modbus_bus": {"protocol": "modbus_rtu"},
            "can_bus": {"protocol": "can"},
        },
        "devices": {
            "plc": {"connection": "modbus_bus"},
            "motor": {"connection": "can_bus"},
        },
        "routes": {
            "motor_speed": {
                "direction": direction,
                **(
                    {"conflict_policy": "last_received_wins"}
                    if direction == "bidirectional"
                    else {}
                ),
                "source": {
                    "device": "plc",
                    "register_type": "holding_register",
                    "address": 100,
                    "datatype": "uint16",
                },
                "destination": {
                    "device": "motor",
                    "can_id": 0x200,
                    "frame_format": "standard",
                    "payload_length": 8,
                    "signal": {
                        "datatype": "uint16",
                        "byte_offset": 0,
                        "length": 2,
                        "byte_order": "big_endian",
                    },
                },
            }
        },
    }


class TestRouteEngine(unittest.TestCase):

    def setUp(self):
        self.modbus = MagicMock()
        self.can = MagicMock()

        self.engine = RouteEngine(
            make_config(),
            {
                "modbus_rtu": self.modbus,
                "can": self.can,
                "bacnet_ip": MagicMock(),
            },
        )

    def tearDown(self):
        self.engine.stop_event.set()

    def test_one_way_forwarding(self):
        descriptor = self.engine.poll_sources[0]

        self.engine._handle_value(descriptor, 1500)

        self.can.write.assert_called_once_with(
            self.engine.routes["motor_speed"]["destination"],
            1500,
        )

    def test_bidirectional_startup_baseline(self):
        engine = RouteEngine(
            make_config("bidirectional"),
            {
                "modbus_rtu": self.modbus,
                "can": self.can,
                "bacnet_ip": MagicMock(),
            },
        )

        source = next(
            item for item in engine.poll_sources
            if item["side"] == "source"
        )

        engine._handle_value(source, 1000)

        self.can.write.assert_not_called()

    def test_bidirectional_forwarding_and_echo_suppression(self):
        engine = RouteEngine(
            make_config("bidirectional"),
            {
                "modbus_rtu": self.modbus,
                "can": self.can,
                "bacnet_ip": MagicMock(),
            },
        )

        source = next(
            item for item in engine.poll_sources
            if item["side"] == "source"
        )

        destination = next(
            item for item in engine.can_sources["can_bus"]
            if item["side"] == "destination"
        )

        # Establish initial values on both endpoints.
        engine._handle_value(source, 1000)
        engine._handle_value(destination, 1000)

        # A new source value must be forwarded.
        engine._handle_value(source, 1200)

        self.can.write.assert_called_once_with(
            engine.routes["motor_speed"]["destination"],
            1200,
        )

        # The destination's matching echo must not be
        # forwarded back to the source.
        engine._handle_value(destination, 1200)

        self.modbus.write.assert_not_called()

        # A genuinely new destination value must travel back.
        engine._handle_value(destination, 1300)

        self.modbus.write.assert_called_once_with(
            engine.routes["motor_speed"]["source"],
            1300,
        )

    def test_write_failure_does_not_crash_engine(self):
        descriptor = self.engine.poll_sources[0]

        self.can.write.side_effect = RuntimeError(
            "Simulated write failure"
        )

        self.engine._handle_value(descriptor, 1500)

        self.can.write.assert_called_once()

    def test_unchanged_values_are_not_forwarded_repeatedly(self):
        descriptor = self.engine.poll_sources[0]

        self.engine._handle_value(descriptor, 1500)
        self.engine._handle_value(descriptor, 1500)
        self.engine._handle_value(descriptor, 1500)

        self.can.write.assert_called_once()
    
    def test_can_worker_dispatches_received_frame(self):
        engine = RouteEngine(
            make_config("bidirectional"),
            {
                "modbus_rtu": self.modbus,
                "can": self.can,
                "bacnet_ip": MagicMock(),
            },
        )

        descriptor = engine.can_sources["can_bus"][0]
        message = MagicMock()
        self.can.decode_frame.return_value = 1200

        # Return one frame, then stop the worker.
        def receive_once(*args, **kwargs):
            engine.stop_event.set()
            return message

        self.can.receive_frame.side_effect = receive_once
        engine._handle_value = MagicMock()

        engine._can_worker("can_bus", [descriptor])

        self.can.decode_frame.assert_called_once_with(
            descriptor["endpoint"],
            message,
        )
        engine._handle_value.assert_called_once_with(descriptor, 1200)
    def test_connect_success(self):
        self.modbus.is_connected.return_value = True
        self.can.is_connected.return_value = True

        result = self.engine.connect()

        self.assertTrue(result)
        self.assertEqual(
            self.engine.connected_connections,
            {"modbus_bus", "can_bus"},
        )

    def test_connect_failure(self):
        self.modbus.is_connected.return_value = False
        self.can.is_connected.return_value = True

        result = self.engine.connect()

        self.assertFalse(result)
        self.assertNotIn(
            "modbus_bus",
            self.engine.connected_connections,
        )
        self.assertIn(
            "can_bus",
            self.engine.connected_connections,
        )
    def test_start_creates_workers_for_connected_connections(self):
        engine = RouteEngine(
            make_config("bidirectional"),
            {
                "modbus_rtu": self.modbus,
                "can": self.can,
                "bacnet_ip": MagicMock(),
            },
        )

        self.modbus.is_connected.return_value = True
        self.can.is_connected.return_value = True

        with patch("route_engine.threading.Thread") as mock_thread:
            result = engine.start()

        self.assertTrue(result)
        self.assertEqual(mock_thread.call_count, 2)
        self.assertEqual(mock_thread.return_value.start.call_count, 2)
        self.assertEqual(len(engine.threads), 2)


if __name__ == "__main__":
    unittest.main()

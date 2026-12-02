
import unittest
from unittest.mock import MagicMock, patch

import can

from adapters.can_adapter import CANAdapter, CANAdapterError


def make_config():
    return {
        "connections": {
            "can_bus_1": {
                "protocol": "can",
                "interface": "vcan0",
                "bitrate": 500000,
            },
            "can_bus_2": {
                "protocol": "can",
                "interface": "vcan1",
                "bitrate": 250000,
            },
            "modbus_bus": {
                "protocol": "modbus_rtu",
                "port": "/dev/ttyUSB0",
            },
        },
        "devices": {
            "motor_1": {"connection": "can_bus_1"},
            "motor_2": {"connection": "can_bus_1"},
            "motor_3": {"connection": "can_bus_2"},
            "plc": {"connection": "modbus_bus"},
        },
    }


def make_endpoint(
    device="motor_1",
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
        "device": device,
        "can_id": can_id,
        "frame_format": frame_format,
        "payload_length": payload_length,
        "signal": {
            "datatype": datatype,
            "byte_offset": byte_offset,
            "byte_order": byte_order,
            "scale": scale,
            "offset": offset,
        },
    }


class TestCANRouteAdapter(unittest.TestCase):

    def setUp(self):
        self.bus_patcher = patch("adapters.can_adapter.can.Bus")
        self.mock_bus_factory = self.bus_patcher.start()
        self.addCleanup(self.bus_patcher.stop)

        self.buses = {}

        def create_bus(*args, **kwargs):
            bus = MagicMock()
            bus.channel = kwargs["channel"]
            self.buses[bus.channel] = bus
            return bus

        self.mock_bus_factory.side_effect = create_bus

        self.adapter = CANAdapter(make_config())
        self.assertTrue(self.adapter.connect())

    def tearDown(self):
        self.adapter.close()

    def test_multiple_connections_created(self):
        self.assertEqual(len(self.adapter.connections), 2)
        self.assertEqual(self.mock_bus_factory.call_count, 2)

        self.mock_bus_factory.assert_any_call(
            interface="socketcan",
            channel="vcan0",
        )

        self.mock_bus_factory.assert_any_call(
            interface="socketcan",
            channel="vcan1",
        )

    def test_multiple_devices_share_connection(self):
        self.assertEqual(
            self.adapter.devices["motor_1"]["connection"],
            "can_bus_1",
        )
        self.assertEqual(
            self.adapter.devices["motor_2"]["connection"],
            "can_bus_1",
        )
        self.assertEqual(
            self.adapter.devices["motor_3"]["connection"],
            "can_bus_2",
        )

    def test_connection_status(self):
        self.assertTrue(self.adapter.is_connected("can_bus_1"))
        self.assertTrue(self.adapter.is_connected("can_bus_2"))

    def test_read_uint16_big_endian(self):
        bus = self.buses["vcan0"]

        bus.recv.return_value = can.Message(
            arbitration_id=0x200,
            data=bytes([0x05, 0xDC, 0, 0, 0, 0, 0, 0]),
            is_extended_id=False,
        )

        value = self.adapter.read(make_endpoint())

        self.assertEqual(value, 1500)

    def test_read_with_scaling_and_offset(self):
        bus = self.buses["vcan0"]

        bus.recv.return_value = can.Message(
            arbitration_id=0x200,
            data=bytes([0x09, 0xC4, 0, 0, 0, 0, 0, 0]),
            is_extended_id=False,
        )

        endpoint = make_endpoint(
            scale=100,
            offset=5,
        )

        value = self.adapter.read(endpoint)

        self.assertEqual(value, 30.0)

    def test_read_uint8(self):
        bus = self.buses["vcan0"]

        bus.recv.return_value = can.Message(
            arbitration_id=0x200,
            data=bytes([42, 0, 0, 0, 0, 0, 0, 0]),
            is_extended_id=False,
        )

        value = self.adapter.read(
            make_endpoint(datatype="uint8")
        )

        self.assertEqual(value, 42)

    def test_read_int16(self):
        bus = self.buses["vcan0"]

        bus.recv.return_value = can.Message(
            arbitration_id=0x200,
            data=bytes([0xFF, 0xFE, 0, 0, 0, 0, 0, 0]),
            is_extended_id=False,
        )

        value = self.adapter.read(
            make_endpoint(datatype="int16")
        )

        self.assertEqual(value, -2)

    def test_read_little_endian(self):
        bus = self.buses["vcan0"]

        bus.recv.return_value = can.Message(
            arbitration_id=0x200,
            data=bytes([0xDC, 0x05, 0, 0, 0, 0, 0, 0]),
            is_extended_id=False,
        )

        value = self.adapter.read(
            make_endpoint(byte_order="little_endian")
        )

        self.assertEqual(value, 1500)

    def test_read_extended_frame(self):
        bus = self.buses["vcan0"]

        bus.recv.return_value = can.Message(
            arbitration_id=0x12345,
            data=bytes([0x00, 0x64, 0, 0, 0, 0, 0, 0]),
            is_extended_id=True,
        )

        endpoint = make_endpoint(
            can_id=0x12345,
            frame_format="extended",
        )

        value = self.adapter.read(endpoint)

        self.assertEqual(value, 100)

    def test_read_ignores_wrong_can_id(self):
        bus = self.buses["vcan0"]

        bus.recv.return_value = can.Message(
            arbitration_id=0x201,
            data=bytes([0, 100, 0, 0, 0, 0, 0, 0]),
            is_extended_id=False,
        )

        value = self.adapter.read(make_endpoint())

        self.assertIsNone(value)

    def test_read_timeout_returns_none(self):
        bus = self.buses["vcan0"]
        bus.recv.return_value = None

        value = self.adapter.read(make_endpoint())

        self.assertIsNone(value)

    def test_write_uint16(self):
        bus = self.buses["vcan0"]

        endpoint = make_endpoint()

        result = self.adapter.write(endpoint, 1500)

        self.assertTrue(result)
        bus.send.assert_called_once()

        message = bus.send.call_args.args[0]

        self.assertEqual(message.arbitration_id, 0x200)
        self.assertEqual(
            message.data,
            bytes([0x05, 0xDC, 0, 0, 0, 0, 0, 0]),
        )
        self.assertFalse(message.is_extended_id)

    def test_write_with_byte_offset(self):
        bus = self.buses["vcan0"]

        endpoint = make_endpoint(
            byte_offset=2,
        )

        self.adapter.write(endpoint, 1500)

        message = bus.send.call_args.args[0]

        self.assertEqual(
            message.data,
            bytes([0, 0, 0x05, 0xDC, 0, 0, 0, 0]),
        )

    def test_write_signed_integer(self):
        bus = self.buses["vcan0"]

        endpoint = make_endpoint(
            datatype="int16",
        )

        self.adapter.write(endpoint, -2)

        message = bus.send.call_args.args[0]

        self.assertEqual(
            message.data[:2],
            bytes([0xFF, 0xFE]),
        )

    def test_write_little_endian(self):
        bus = self.buses["vcan0"]

        endpoint = make_endpoint(
            byte_order="little_endian",
        )

        self.adapter.write(endpoint, 1500)

        message = bus.send.call_args.args[0]

        self.assertEqual(
            message.data[:2],
            bytes([0xDC, 0x05]),
        )

    def test_write_with_scaling_and_offset(self):
        bus = self.buses["vcan0"]

        endpoint = make_endpoint(
            scale=100,
            offset=5,
        )

        self.adapter.write(endpoint, 30)

        message = bus.send.call_args.args[0]

        self.assertEqual(
            message.data[:2],
            bytes([0x09, 0xC4]),
        )

    def test_write_extended_frame(self):
        bus = self.buses["vcan0"]

        endpoint = make_endpoint(
            can_id=0x12345,
            frame_format="extended",
        )

        self.adapter.write(endpoint, 100)

        message = bus.send.call_args.args[0]

        self.assertEqual(message.arbitration_id, 0x12345)
        self.assertTrue(message.is_extended_id)

    def test_reject_invalid_standard_can_id(self):
        with self.assertRaises(ValueError):
            self.adapter.write(
                make_endpoint(can_id=0x800),
                100,
            )

    def test_reject_invalid_extended_can_id(self):
        with self.assertRaises(ValueError):
            self.adapter.write(
                make_endpoint(
                    can_id=0x20000000,
                    frame_format="extended",
                ),
                100,
            )

    def test_reject_unsupported_datatype(self):
        with self.assertRaises(NotImplementedError):
            self.adapter.read(
                make_endpoint(datatype="float")
            )

    def test_reject_value_outside_uint16_range(self):
        with self.assertRaises(ValueError):
            self.adapter.write(
                make_endpoint(),
                65536,
            )

    def test_reject_invalid_payload_length(self):
        with self.assertRaises(ValueError):
            self.adapter.read(
                make_endpoint(payload_length=9)
            )

    def test_reject_non_representable_scaled_value(self):
        with self.assertRaises(ValueError):
            self.adapter.write(
                make_endpoint(scale=10),
                1.05,
            )

    def test_write_uses_correct_connection(self):
        bus = self.buses["vcan1"]

        endpoint = make_endpoint(
            device="motor_3",
            can_id=0x300,
        )

        self.adapter.write(endpoint, 500)

        bus.send.assert_called_once()

        self.buses["vcan0"].send.assert_not_called()

    def test_unknown_device_rejected(self):
        with self.assertRaises(KeyError):
            self.adapter.read(
                make_endpoint(device="unknown")
            )

    def test_connection_error_marks_connection_down(self):
        bus = self.buses["vcan0"]
        bus.recv.side_effect = can.CanError("simulated failure")

        with self.assertRaises(ConnectionError):
            self.adapter.read(make_endpoint())

        self.assertFalse(
            self.adapter.is_connected("can_bus_1")
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

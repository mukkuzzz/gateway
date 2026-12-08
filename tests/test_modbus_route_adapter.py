
import unittest
from unittest.mock import MagicMock, patch

from adapters.modbus_adapter import (
    ModbusAdapter,
    ModbusAdapterError,
)


def make_config():
    return {
        "connections": {
            "modbus_bus_1": {
                "protocol": "modbus_rtu",
                "port": "/dev/ttyUSB0",
                "baudrate": 9600,
                "parity": "N",
                "stopbits": 1,
                "bytesize": 8,
                "timeout_ms": 1000,
                "retries": 3,
            },
            "modbus_bus_2": {
                "protocol": "modbus_rtu",
                "port": "/dev/ttyUSB1",
                "baudrate": 19200,
                "parity": "E",
                "stopbits": 1,
                "bytesize": 8,
                "timeout_ms": 1500,
                "retries": 2,
            },
            "can_bus": {
                "protocol": "can",
                "interface": "vcan0",
                "bitrate": 500000,
            },
        },
        "devices": {
            "plc_1": {
                "connection": "modbus_bus_1",
                "slave_id": 1,
            },
            "plc_2": {
                "connection": "modbus_bus_1",
                "slave_id": 2,
            },
            "plc_3": {
                "connection": "modbus_bus_2",
                "slave_id": 5,
            },
            "motor_controller": {
                "connection": "can_bus",
            },
        },
        "routes": {},
    }


class TestModbusRouteAdapter(unittest.TestCase):

    def setUp(self):
        self.client_patcher = patch(
            "adapters.modbus_adapter.ModbusSerialClient"
        )
        self.client_factory = self.client_patcher.start()
        self.addCleanup(self.client_patcher.stop)

        self.clients = {}

        def create_client(*args, **kwargs):
            client = MagicMock()
            client.connect.return_value = True
            client.port = kwargs.get("port")
            self.clients[client.port] = client
            return client

        self.client_factory.side_effect = create_client

        self.adapter = ModbusAdapter(make_config())

        for name in self.adapter.clients:
            self.assertTrue(self.adapter.connect(name))

    def tearDown(self):
        self.adapter.close()

    def test_multiple_connections_created(self):
        self.assertEqual(len(self.adapter.clients), 2)

        self.assertIn("modbus_bus_1", self.adapter.clients)
        self.assertIn("modbus_bus_2", self.adapter.clients)

        self.assertEqual(
            self.client_factory.call_count,
            2,
        )

    def test_multiple_devices_share_connection(self):
        self.assertEqual(
            self.adapter.devices["plc_1"]["connection"],
            "modbus_bus_1",
        )

        self.assertEqual(
            self.adapter.devices["plc_2"]["connection"],
            "modbus_bus_1",
        )

        self.assertEqual(
            self.adapter.devices["plc_3"]["connection"],
            "modbus_bus_2",
        )

    def test_read_uses_correct_slave_and_register(self):
        client = self.clients["/dev/ttyUSB0"]

        client.read_holding_registers.return_value = MagicMock(
            registers=[2500],
            isError=lambda: False,
        )

        endpoint = {
            "device": "plc_2",
            "register_type": "holding_register",
            "address": 100,
            "datatype": "uint16",
            "scale": 100,
            "offset": 0,
        }

        value = self.adapter.read(endpoint)

        self.assertEqual(value, 25.0)

        client.read_holding_registers.assert_called_once_with(
            address=100,
            count=1,
            device_id=2,
        )

    def test_read_uses_second_connection(self):
        client = self.clients["/dev/ttyUSB1"]

        client.read_holding_registers.return_value = MagicMock(
            registers=[1500],
            isError=lambda: False,
        )

        endpoint = {
            "device": "plc_3",
            "register_type": "holding_register",
            "address": 200,
            "datatype": "uint16",
        }

        value = self.adapter.read(endpoint)

        self.assertEqual(value, 1500)

        client.read_holding_registers.assert_called_once_with(
            address=200,
            count=1,
            device_id=5,
        )

    def test_input_register_read(self):
        client = self.clients["/dev/ttyUSB0"]

        client.read_input_registers.return_value = MagicMock(
            registers=[1234],
            isError=lambda: False,
        )

        endpoint = {
            "device": "plc_1",
            "register_type": "input_register",
            "address": 10,
            "datatype": "uint16",
        }

        value = self.adapter.read(endpoint)

        self.assertEqual(value, 1234)

        client.read_input_registers.assert_called_once_with(
            address=10,
            count=1,
            device_id=1,
        )

    def test_write_uses_correct_slave(self):
        client = self.clients["/dev/ttyUSB0"]

        client.write_register.return_value = MagicMock(
            isError=lambda: False,
        )

        client.read_holding_registers.return_value = MagicMock(
            registers=[3000],
            isError=lambda: False,
        )

        endpoint = {
            "device": "plc_2",
            "register_type": "holding_register",
            "address": 101,
            "datatype": "uint16",
            "scale": 100,
            "offset": 0,
        }

        result = self.adapter.write(endpoint, 30.0)

        self.assertTrue(result)

        client.write_register.assert_called_once_with(
            address=101,
            value=3000,
            device_id=2,
        )

    def test_read_applies_offset(self):
        client = self.clients["/dev/ttyUSB0"]

        client.read_holding_registers.return_value = MagicMock(
            registers=[2500],
            isError=lambda: False,
        )

        endpoint = {
            "device": "plc_2",
            "register_type": "holding_register",
            "address": 100,
            "datatype": "uint16",
            "scale": 100,
            "offset": 5,
        }

        value = self.adapter.read(endpoint)

        self.assertEqual(value, 30.0)

    def test_write_applies_offset(self):
        client = self.clients["/dev/ttyUSB0"]

        client.write_register.return_value = MagicMock(
            isError=lambda: False,
        )

        client.read_holding_registers.return_value = MagicMock(
            registers=[2500],
            isError=lambda: False,
        )

        endpoint = {
            "device": "plc_2",
            "register_type": "holding_register",
            "address": 101,
            "datatype": "uint16",
            "scale": 100,
            "offset": 5,
        }

        result = self.adapter.write(endpoint, 30.0)

        self.assertTrue(result)

        client.write_register.assert_called_once_with(
            address=101,
            value=2500,
            device_id=2,
        )

    def test_write_rejects_non_representable_value(self):
        endpoint = {
            "device": "plc_2",
            "register_type": "holding_register",
            "address": 101,
            "datatype": "uint16",
            "scale": 100,
            "offset": 0,
        }

        with self.assertRaises(ValueError):
            self.adapter.write(endpoint, 30.005)

    def test_write_rejects_out_of_range_value(self):
        endpoint = {
            "device": "plc_2",
            "register_type": "holding_register",
            "address": 101,
            "datatype": "uint8",
            "scale": 1,
            "offset": 0,
        }

        with self.assertRaises(ValueError):
            self.adapter.write(endpoint, 300)

    def test_input_register_write_rejected(self):
        endpoint = {
            "device": "plc_1",
            "register_type": "input_register",
            "address": 10,
            "datatype": "uint16",
        }

        with self.assertRaises(PermissionError):
            self.adapter.write(endpoint, 100)

    def test_unsupported_datatype_rejected(self):
        endpoint = {
            "device": "plc_1",
            "register_type": "holding_register",
            "address": 10,
            "datatype": "float",
        }

        with self.assertRaises(NotImplementedError):
            self.adapter.read(endpoint)

    def test_signed_register_decoding(self):
        self.assertEqual(
            self.adapter._decode_register(65535, "int16"),
            -1,
        )

    def test_signed_register_encoding(self):
        self.assertEqual(
            self.adapter._encode_register(-100, "int16"),
            65436,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

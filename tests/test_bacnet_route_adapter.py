from bacpypes3.apdu import ErrorRejectAbortNack
from adapters.bacnet_adapter import BACnetAdapterError
import unittest
from unittest.mock import patch

from adapters.bacnet_adapter import BACnetAdapter


class FakeBACnetApplication:
    """Mock BACnet application; no real network communication."""

    def __init__(self, initial_value=12.5):
        self.value = initial_value
        self.read_calls = []
        self.write_calls = []
        self.closed = False

    async def read_property(self, address, objid, prop):
        self.read_calls.append((address, objid, prop))
        return self.value

    async def write_property(
        self, address, objid, prop, value, priority=None
    ):
        self.write_calls.append(
            (address, objid, prop, value, priority)
        )
        self.value = value

    def close(self):
        self.closed = True


class TestBACnetRouteAdapter(unittest.TestCase):

    def setUp(self):
        self.app1 = FakeBACnetApplication()
        self.app2 = FakeBACnetApplication(20.0)

        self.config = {
            "connections": {
                "bacnet_network_1": {
                    "protocol": "bacnet_ip",
                    "local_address": "127.0.0.1/8:47809",
                    "local_device_instance": 9000,
                },
                "bacnet_network_2": {
                    "protocol": "bacnet_ip",
                    "local_address": "127.0.0.1/8:47810",
                    "local_device_instance": 9001,
                },
            },
            "devices": {
                "building_controller": {
                    "connection": "bacnet_network_1",
                    "device_instance": 1001,
                    "remote_address": "127.0.0.1:47808",
                },
                "room_controller": {
                    "connection": "bacnet_network_1",
                    "device_instance": 1002,
                    "remote_address": "127.0.0.2:47808",
                },
                "second_controller": {
                    "connection": "bacnet_network_2",
                    "device_instance": 2001,
                    "remote_address": "127.0.0.3:47808",
                },
            },
        }

        self.app_patcher = patch(
            "adapters.bacnet_adapter.Application.from_args",
            side_effect=[self.app1, self.app2],
        )
        self.mock_from_args = self.app_patcher.start()
        self.addCleanup(self.app_patcher.stop)

        self.adapter = BACnetAdapter(self.config)
        self.adapter.connect()

    def tearDown(self):
        self.adapter.close()

    def make_endpoint(
        self,
        device="building_controller",
        object_type="analog-value",
        datatype="real",
        scale=1,
        offset=0,
    ):
        return {
            "device": device,
            "object_type": object_type,
            "object_instance": 1,
            "property": "present-value",
            "datatype": datatype,
            "scale": scale,
            "offset": offset,
        }

    def test_multiple_connections(self):
        self.assertTrue(
            self.adapter.is_connected("bacnet_network_1")
        )
        self.assertTrue(
            self.adapter.is_connected("bacnet_network_2")
        )
        self.assertEqual(self.mock_from_args.call_count, 2)

    def test_multiple_devices_share_connection(self):
        endpoint1 = self.make_endpoint(
            device="building_controller"
        )
        endpoint2 = self.make_endpoint(
            device="room_controller"
        )

        self.adapter.read(endpoint1)
        self.adapter.read(endpoint2)

        self.assertEqual(len(self.app1.read_calls), 2)
        self.assertEqual(len(self.app2.read_calls), 0)

    def test_read_uses_correct_connection(self):
        endpoint = self.make_endpoint(
            device="second_controller"
        )

        value = self.adapter.read(endpoint)

        self.assertEqual(value, 20.0)
        self.assertEqual(len(self.app1.read_calls), 0)
        self.assertEqual(len(self.app2.read_calls), 1)

    def test_read_applies_scaling_and_offset(self):
        endpoint = self.make_endpoint(
            scale=10,
            offset=2,
        )

        value = self.adapter.read(endpoint)

        self.assertAlmostEqual(value, 3.25)

    def test_write_applies_reverse_scaling(self):
        endpoint = self.make_endpoint(
            scale=10,
            offset=2,
        )

        result = self.adapter.write(endpoint, 25.0)

        self.assertTrue(result)
        self.assertEqual(len(self.app1.write_calls), 1)

        written_value = self.app1.write_calls[0][3]
        priority = self.app1.write_calls[0][4]

        self.assertAlmostEqual(written_value, 230.0)
        self.assertEqual(priority, 8)

    def test_write_readback_verification(self):
        endpoint = self.make_endpoint()

        result = self.adapter.write(endpoint, 30.0)

        self.assertTrue(result)
        self.assertAlmostEqual(self.app1.value, 30.0)

    def test_analog_input_write_rejected(self):
        endpoint = self.make_endpoint(
            object_type="analog-input"
        )

        with self.assertRaises(Exception):
            self.adapter.write(endpoint, 25.0)

        self.assertEqual(len(self.app1.write_calls), 0)

    def test_unsupported_datatype_rejected(self):
        endpoint = self.make_endpoint(
            datatype="string"
        )

        with self.assertRaises(Exception):
            self.adapter.read(endpoint)

    def test_unknown_device_rejected(self):
        endpoint = self.make_endpoint(
            device="unknown_device"
        )

        with self.assertRaises(Exception):
            self.adapter.read(endpoint)

    def test_invalid_scale_rejected(self):
        endpoint = self.make_endpoint(scale=0)

        with self.assertRaises(Exception):
            self.adapter.read(endpoint)
    def test_read_rejection_does_not_close_connection(self):
        endpoint = self.make_endpoint()

        def reject(coroutine, timeout):
            coroutine.close()
            raise ErrorRejectAbortNack("read rejected")

        with patch.object(
            self.adapter,
            "_run_async",
            side_effect=reject,
        ):
            with self.assertRaises(BACnetAdapterError):
                self.adapter.read(endpoint)

        self.assertTrue(
            self.adapter.is_connected("bacnet_network_1")
        )
        self.assertFalse(self.app1.closed)

    def test_write_rejection_does_not_close_connection(self):
        endpoint = self.make_endpoint()

        def reject(coroutine, timeout):
            coroutine.close()
            raise ErrorRejectAbortNack("write rejected")

        with patch.object(
            self.adapter,
            "_run_async",
            side_effect=reject,
        ):
            with self.assertRaises(BACnetAdapterError):
                self.adapter.write(endpoint, 25.0)

        self.assertTrue(
            self.adapter.is_connected("bacnet_network_1")
        )
        self.assertFalse(self.app1.closed)

        
    def test_close_shuts_down_connections(self):
        self.adapter.close()

        self.assertTrue(self.app1.closed)
        self.assertTrue(self.app2.closed)


if __name__ == "__main__":
    unittest.main()

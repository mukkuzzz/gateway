
import unittest
from copy import deepcopy

from config_validator import (
    load_and_validate_config,
    validate_config,
    ConfigurationError,
)


class TestRouteProtocolValidation(unittest.TestCase):

    def setUp(self):
        self.config = load_and_validate_config()

    def test_can_to_can_rejected(self):
        config = deepcopy(self.config)

        config["devices"]["motor_controller_2"] = {
            "connection": "can_bus"
        }

        route = config["routes"]["motor_speed"]

        can_endpoint = deepcopy(route["destination"])
        can_endpoint["device"] = "motor_controller_2"
        can_endpoint["can_id"] = 0x201

        route["source"] = can_endpoint
        route["destination"]["device"] = "motor_controller"
        route["direction"] = "one_way"

        with self.assertRaisesRegex(
            ConfigurationError,
            "different protocols"
        ):
            validate_config(config)

    def test_can_to_modbus_accepted(self):
        config = deepcopy(self.config)

        route = config["routes"]["motor_speed"]

        original_can = deepcopy(route["destination"])
        original_modbus = deepcopy(route["source"])

        original_can["device"] = "motor_controller"
        original_modbus["device"] = "plc"

        route["source"] = original_can
        route["destination"] = original_modbus
        route["direction"] = "one_way"

        self.assertTrue(validate_config(config))


if __name__ == "__main__":
    unittest.main()

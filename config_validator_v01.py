
import math
import yaml


class ConfigurationError(Exception):
    """Raised when the gateway configuration is invalid."""


def require(condition, message):
    if not condition:
        raise ConfigurationError(message)


def validate_config(config):
    require(isinstance(config, dict), "Root configuration must be a mapping")
    require("points" in config, "Missing 'points' section")

    points = config["points"]

    require(isinstance(points, dict), "'points' must be a mapping")
    require(bool(points), "No points defined")

    used_modbus_addresses = {}
    used_can_ids = {}
    used_bacnet_objects = {}

    for name, settings in points.items():
        prefix = f"Point '{name}'"

        require(isinstance(name, str) and name.strip(),
                "Point names must be non-empty strings")

        require(isinstance(settings, dict),
                f"{prefix}: configuration must be a mapping")

        # General point properties
        for field in ("unit", "writable", "initial_value"):
            require(field in settings,
                    f"{prefix}: missing '{field}'")

        require(isinstance(settings["unit"], str) and settings["unit"].strip(),
                f"{prefix}: unit must be a non-empty string")

        require(type(settings["writable"]) is bool,
                f"{prefix}: writable must be true or false")

        initial = settings["initial_value"]

        require(
            isinstance(initial, (int, float))
            and not isinstance(initial, bool)
            and math.isfinite(initial),
            f"{prefix}: initial_value must be a finite number"
        )

        # Require all three protocol mappings
        for protocol in ("modbus", "can", "bacnet"):
            require(protocol in settings,
                    f"{prefix}: missing '{protocol}' mapping")

            require(isinstance(settings[protocol], dict),
                    f"{prefix}: '{protocol}' mapping must be a mapping")

        # Modbus validation
        modbus = settings["modbus"]

        require(modbus.get("type") == "holding_register",
                f"{prefix}: unsupported Modbus register type")

        address = modbus.get("address")

        require(
            type(address) is int and 0 <= address <= 65535,
            f"{prefix}: invalid Modbus address"
        )

        scale = modbus.get("scale")

        require(
            isinstance(scale, (int, float))
            and not isinstance(scale, bool)
            and math.isfinite(scale)
            and scale > 0,
            f"{prefix}: Modbus scale must be positive and finite"
        )

        require(address not in used_modbus_addresses,
                f"{prefix}: duplicate Modbus address {address}")

        used_modbus_addresses[address] = name

        # CAN validation
        can_mapping = settings["can"]

        can_id = can_mapping.get("id")

        require(
            type(can_id) is int and 0 <= can_id <= 0x7FF,
            f"{prefix}: invalid standard CAN ID"
        )

        require(can_mapping.get("encoding") == "uint16_be",
                f"{prefix}: unsupported CAN encoding")

        can_scale = can_mapping.get("scale")

        require(
            isinstance(can_scale, (int, float))
            and not isinstance(can_scale, bool)
            and math.isfinite(can_scale)
            and can_scale > 0,
            f"{prefix}: CAN scale must be positive and finite"
        )

        require(can_id not in used_can_ids,
                f"{prefix}: duplicate CAN ID 0x{can_id:X}")

        used_can_ids[can_id] = name

        # BACnet validation
        bacnet = settings["bacnet"]

        object_type = bacnet.get("object_type")
        instance = bacnet.get("instance")
        property_name = bacnet.get("property")

        require(
            object_type in ("analog-input", "analog-value"),
            f"{prefix}: unsupported BACnet object type"
        )

        require(
            type(instance) is int and 0 <= instance <= 4194303,
            f"{prefix}: invalid BACnet instance number"
        )

        require(
            property_name == "present-value",
            f"{prefix}: unsupported BACnet property"
        )

        object_key = (object_type, instance)

        require(
            object_key not in used_bacnet_objects,
            f"{prefix}: duplicate BACnet object {object_key}"
        )

        used_bacnet_objects[object_key] = name

    return True


def load_and_validate_config(path="config/points.yaml"):
    try:
        with open(path, "r") as file:
            config = yaml.safe_load(file)

    except (OSError, yaml.YAMLError) as error:
        raise ConfigurationError(
            f"Could not load configuration: {error}"
        ) from error

    validate_config(config)

    return config

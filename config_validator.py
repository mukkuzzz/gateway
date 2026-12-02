
import yaml


class ConfigurationError(Exception):
    """Raised when the gateway configuration is invalid."""


SUPPORTED_PROTOCOLS = {
    "modbus_rtu",
    "can",
    "bacnet_ip",
}

SUPPORTED_DIRECTIONS = {
    "one_way",
    "bidirectional",
}

SUPPORTED_DATATYPES = {
    "uint8",
    "uint16",
    "uint32",
    "int16",
    "int32",
    "float",
    "real",
}

SUPPORTED_REGISTER_TYPES = {
    "holding_register",
    "input_register",
}

SUPPORTED_BACNET_OBJECTS = {
    "analog-input",
    "analog-value",
}

SUPPORTED_PROPERTIES = {
    "present-value",
}

SUPPORTED_BYTE_ORDERS = {
    "big_endian",
    "little_endian",
}

SUPPORTED_FRAME_FORMATS = {
    "standard",
    "extended",
}

SUPPORTED_PARITIES = {
    "N",
    "E",
    "O",
}

SUPPORTED_LOG_LEVELS = {
    "DEBUG",
    "INFO",
    "WARNING",
    "ERROR",
    "CRITICAL",
}


def require(condition, message):
    if not condition:
        raise ConfigurationError(message)


def require_string(value, message):
    require(
        isinstance(value, str) and bool(value.strip()),
        message
    )


def require_integer(value, minimum, maximum, message):
    require(
        type(value) is int and minimum <= value <= maximum,
        message
    )


def require_number(value, message):
    require(
        type(value) in (int, float),
        message
    )


def validate_connection(name, settings):
    prefix = f"Connection '{name}'"

    require_string(name, "Connection names must be non-empty")

    require(
        isinstance(settings, dict),
        f"{prefix}: configuration must be a mapping"
    )

    protocol = settings.get("protocol")

    require(
        protocol in SUPPORTED_PROTOCOLS,
        f"{prefix}: unsupported protocol '{protocol}'"
    )

    # Modbus RTU
    if protocol == "modbus_rtu":

        require_string(
            settings.get("port"),
            f"{prefix}: missing or invalid serial port"
        )

        require_integer(
            settings.get("baudrate"),
            1,
            4000000,
            f"{prefix}: invalid baudrate"
        )

        require(
            settings.get("parity") in SUPPORTED_PARITIES,
            f"{prefix}: invalid parity"
        )

        require(
            settings.get("stopbits") in (1, 1.5, 2),
            f"{prefix}: invalid stopbits"
        )

        require(
            settings.get("bytesize") in (7, 8),
            f"{prefix}: invalid bytesize"
        )

        require_integer(
            settings.get("timeout_ms"),
            1,
            60000,
            f"{prefix}: invalid timeout_ms"
        )

        require_integer(
            settings.get("retries"),
            0,
            100,
            f"{prefix}: invalid retries"
        )

    # CAN
    elif protocol == "can":

        require_string(
            settings.get("interface"),
            f"{prefix}: missing CAN interface"
        )

        require_integer(
            settings.get("bitrate"),
            1,
            10000000,
            f"{prefix}: invalid CAN bitrate"
        )

    # BACnet/IP
    elif protocol == "bacnet_ip":

        require_string(
            settings.get("local_address"),
            f"{prefix}: missing BACnet local_address"
        )

        require_integer(
            settings.get("local_device_instance"),
            0,
            4194303,
            f"{prefix}: invalid local_device_instance"
        )


def validate_device(name, settings, connections):
    prefix = f"Device '{name}'"

    require_string(name, "Device names must be non-empty")

    require(
        isinstance(settings, dict),
        f"{prefix}: configuration must be a mapping"
    )

    connection_name = settings.get("connection")

    require(
        connection_name in connections,
        f"{prefix}: unknown connection '{connection_name}'"
    )

    protocol = connections[connection_name]["protocol"]

    if protocol == "modbus_rtu":

        require_integer(
            settings.get("slave_id"),
            1,
            247,
            f"{prefix}: invalid Modbus slave_id"
        )

    elif protocol == "bacnet_ip":

        require_integer(
            settings.get("device_instance"),
            0,
            4194303,
            f"{prefix}: invalid BACnet device_instance"
        )

        require_string(
            settings.get("remote_address"),
            f"{prefix}: missing BACnet remote_address"
        )


def validate_conversion(endpoint, prefix):
    datatype = endpoint.get("datatype")

    require(
        datatype in SUPPORTED_DATATYPES,
        f"{prefix}: unsupported datatype '{datatype}'"
    )

    scale = endpoint.get("scale", 1)
    offset = endpoint.get("offset", 0)

    require_number(
        scale,
        f"{prefix}: scale must be numeric"
    )

    require(
        scale != 0,
        f"{prefix}: scale cannot be zero"
    )

    require_number(
        offset,
        f"{prefix}: offset must be numeric"
    )


def validate_endpoint(endpoint, label, route_name, devices, connections):
    prefix = f"Route '{route_name}' {label}"

    require(
        isinstance(endpoint, dict),
        f"{prefix}: endpoint must be a mapping"
    )

    device_name = endpoint.get("device")

    require(
        device_name in devices,
        f"{prefix}: unknown device '{device_name}'"
    )

    device = devices[device_name]
    connection_name = device["connection"]
    protocol = connections[connection_name]["protocol"]

    if protocol != "can":
        validate_conversion(endpoint, prefix)

    if protocol == "modbus_rtu":

        require(
            endpoint.get("register_type") in SUPPORTED_REGISTER_TYPES,
            f"{prefix}: invalid register_type"
        )

        require_integer(
            endpoint.get("address"),
            0,
            65535,
            f"{prefix}: invalid Modbus address"
        )

    elif protocol == "can":

        frame_format = endpoint.get("frame_format")

        require(
            frame_format in SUPPORTED_FRAME_FORMATS,
            f"{prefix}: invalid frame_format"
        )

        can_id = endpoint.get("can_id")

        if frame_format == "standard":
            require_integer(
                can_id,
                0,
                0x7FF,
                f"{prefix}: invalid standard CAN ID"
            )
        else:
            require_integer(
                can_id,
                0,
                0x1FFFFFFF,
                f"{prefix}: invalid extended CAN ID"
            )

        require_integer(
            endpoint.get("payload_length"),
            1,
            8,
            f"{prefix}: classic CAN payload_length must be 1-8"
        )

        signal = endpoint.get("signal")

        require(
            isinstance(signal, dict),
            f"{prefix}: CAN endpoint requires a signal mapping"
        )

        signal_datatype = signal.get("datatype")

        require(
            signal_datatype in SUPPORTED_DATATYPES,
            f"{prefix}: invalid CAN signal datatype"
        )

        byte_offset = signal.get("byte_offset")
        length = signal.get("length")
        payload_length = endpoint["payload_length"]

        require_integer(
            byte_offset,
            0,
            7,
            f"{prefix}: invalid CAN byte_offset"
        )

        require_integer(
            length,
            1,
            8,
            f"{prefix}: invalid CAN signal length"
        )

        require(
            byte_offset + length <= payload_length,
            f"{prefix}: CAN signal exceeds payload length"
        )

        require(
            signal.get("byte_order") in SUPPORTED_BYTE_ORDERS,
            f"{prefix}: invalid CAN byte_order"
        )

        signal_scale = signal.get("scale", 1)
        signal_offset = signal.get("offset", 0)

        require_number(
            signal_scale,
            f"{prefix}: CAN signal scale must be numeric"
        )

        require(
            signal_scale != 0,
            f"{prefix}: CAN signal scale cannot be zero"
        )

        require_number(
            signal_offset,
            f"{prefix}: CAN signal offset must be numeric"
        )

    elif protocol == "bacnet_ip":

        require(
            endpoint.get("object_type") in SUPPORTED_BACNET_OBJECTS,
            f"{prefix}: unsupported BACnet object_type"
        )

        require_integer(
            endpoint.get("object_instance"),
            0,
            4194303,
            f"{prefix}: invalid BACnet object_instance"
        )

        require(
            endpoint.get("property") in SUPPORTED_PROPERTIES,
            f"{prefix}: unsupported BACnet property"
        )


def endpoint_is_writable(endpoint, devices, connections):
    device = devices[endpoint["device"]]
    protocol = connections[device["connection"]]["protocol"]

    if protocol == "modbus_rtu":
        return endpoint["register_type"] == "holding_register"

    if protocol == "bacnet_ip":
        return endpoint["object_type"] == "analog-value"

    if protocol == "can":
        return True

    return False


def validate_route(name, settings, devices, connections):
    prefix = f"Route '{name}'"

    require_string(name, "Route names must be non-empty")

    require(
        isinstance(settings, dict),
        f"{prefix}: configuration must be a mapping"
    )

    direction = settings.get("direction")

    require(
        direction in SUPPORTED_DIRECTIONS,
        f"{prefix}: invalid direction"
    )

    source = settings.get("source")
    destination = settings.get("destination")

    validate_endpoint(
        source,
        "source",
        name,
        devices,
        connections
    )

    validate_endpoint(
        destination,
        "destination",
        name,
        devices,
        connections
    )

    # Ensure routes connect different protocols
    source_device = devices[source["device"]]
    destination_device = devices[destination["device"]]

    source_protocol = connections[
        source_device["connection"]
        ]["protocol"]

    destination_protocol = connections[
        destination_device["connection"]
        ]["protocol"]

    require(
        source_protocol != destination_protocol,
        f"{prefix}: source and destination must use different protocols"
    )

    if direction == "one_way":
        require(
            endpoint_is_writable(destination, devices, connections),
            f"{prefix}: destination endpoint is read-only"
        )

    elif direction == "bidirectional":

        require(
            endpoint_is_writable(source, devices, connections),
            f"{prefix}: source endpoint cannot receive writes"
        )

        require(
            endpoint_is_writable(destination, devices, connections),
            f"{prefix}: destination endpoint cannot receive writes"
        )

        require(
            settings.get("conflict_policy") == "last_received_wins",
            f"{prefix}: bidirectional routes require "
            "conflict_policy: last_received_wins"
        )


def validate_logging(settings):
    require(
        isinstance(settings, dict),
        "Logging configuration must be a mapping"
    )

    require(
        settings.get("level") in SUPPORTED_LOG_LEVELS,
        "Logging: invalid level"
    )

    require_string(
        settings.get("file"),
        "Logging: missing or invalid file"
    )

    require_integer(
        settings.get("max_bytes"),
        1,
        1000000000,
        "Logging: invalid max_bytes"
    )

    require_integer(
        settings.get("backup_count"),
        0,
        100,
        "Logging: invalid backup_count"
    )


def validate_monitoring(settings):
    require(
        isinstance(settings, dict),
        "Monitoring configuration must be a mapping"
    )

    require_integer(
        settings.get("health_check_interval_ms"),
        1,
        3600000,
        "Monitoring: invalid health_check_interval_ms"
    )

    require_integer(
        settings.get("stale_after_ms"),
        1,
        3600000,
        "Monitoring: invalid stale_after_ms"
    )

    require_integer(
        settings.get("reconnect_interval_ms"),
        1,
        3600000,
        "Monitoring: invalid reconnect_interval_ms"
    )


def validate_config(config):
    require(
        isinstance(config, dict),
        "Root configuration must be a mapping"
    )

    required_sections = (
        "connections",
        "devices",
        "routes",
        "logging",
        "monitoring",
    )

    for section in required_sections:
        require(
            section in config,
            f"Missing '{section}' section"
        )

    connections = config["connections"]
    devices = config["devices"]
    routes = config["routes"]

    for name, settings in connections.items():
        validate_connection(name, settings)

    require(
        bool(connections),
        "Connections section cannot be empty"
    )

    for name, settings in devices.items():
        validate_device(name, settings, connections)

    require(
        bool(devices),
        "Devices section cannot be empty"
    )

    for name, settings in routes.items():
        validate_route(name, settings, devices, connections)

    require(
        bool(routes),
        "Routes section cannot be empty"
    )

    validate_logging(config["logging"])
    validate_monitoring(config["monitoring"])

    return True


def load_and_validate_config(path="config/gateway.yaml"):
    try:
        with open(path, "r", encoding="utf-8") as file:
            config = yaml.safe_load(file)

    except (OSError, yaml.YAMLError) as error:
        raise ConfigurationError(
            f"Could not load configuration: {error}"
        ) from error

    validate_config(config)

    return config

import logging
import math
import threading

import can


logger = logging.getLogger("can_adapter")


class CANAdapterError(Exception):
    """Base exception for CAN adapter errors."""


class CANAdapter:
    SUPPORTED_DATATYPES = {
        "uint8": (1, False),
        "uint16": (2, False),
        "int16": (2, True),
    }

    def __init__(self, config):
        self.config = config

        self.connections = {}
        self.devices = {}
        self.buses = {}
        self.connected = {}
        self.locks = {}

        for name, settings in config["connections"].items():
            if settings.get("protocol") != "can":
                continue

            self.connections[name] = settings
            self.buses[name] = None
            self.connected[name] = False
            self.locks[name] = threading.RLock()

        for name, settings in config["devices"].items():
            connection_name = settings.get("connection")

            if connection_name in self.connections:
                self.devices[name] = {
                    "connection": connection_name,
                }

    def connect(self, connection_name=None):
        """Connect one CAN interface or all configured interfaces."""

        names = (
            [connection_name]
            if connection_name is not None
            else list(self.connections)
        )

        results = []

        for name in names:
            results.append(self._connect_one(name))

        return all(results)

    def _connect_one(self, connection_name):
        if connection_name not in self.connections:
            raise KeyError(
                f"Unknown CAN connection: {connection_name}"
            )

        with self.locks[connection_name]:
            if self.connected[connection_name]:
                return True

            settings = self.connections[connection_name]

            try:
                bus = can.Bus(
                    interface="socketcan",
                    channel=settings["interface"],
                )

                self.buses[connection_name] = bus
                self.connected[connection_name] = True

                logger.info(
                    "CAN connection established: %s (%s)",
                    connection_name,
                    settings["interface"],
                )

                return True

            except (can.CanError, OSError) as error:
                logger.error(
                    "Failed to connect CAN interface %s: %s",
                    connection_name,
                    error,
                )
                self.connected[connection_name] = False
                self.buses[connection_name] = None
                return False

    def is_connected(self, connection_name):
        if connection_name not in self.connections:
            raise KeyError(
                f"Unknown CAN connection: {connection_name}"
            )

        return self.connected[connection_name]

    def _resolve_endpoint(self, endpoint):
        if not isinstance(endpoint, dict):
            raise TypeError("CAN endpoint must be a dictionary")

        device_name = endpoint.get("device")

        if device_name not in self.devices:
            raise KeyError(
                f"Unknown CAN device: {device_name}"
            )

        connection_name = self.devices[device_name]["connection"]

        if not self.connected[connection_name]:
            raise ConnectionError(
                f"CAN connection is not connected: {connection_name}"
            )

        can_id = endpoint.get("can_id")
        frame_format = endpoint.get("frame_format", "standard")

        if (
            isinstance(can_id, bool)
            or not isinstance(can_id, int)
        ):
            raise ValueError("CAN ID must be an integer")

        if frame_format == "standard":
            if not 0 <= can_id <= 0x7FF:
                raise ValueError("Standard CAN ID must be 0–2047")
            is_extended = False

        elif frame_format == "extended":
            if not 0 <= can_id <= 0x1FFFFFFF:
                raise ValueError("Extended CAN ID is out of range")
            is_extended = True

        else:
            raise ValueError(
                f"Unsupported CAN frame format: {frame_format}"
            )

        payload_length = endpoint.get("payload_length", 8)

        if (
            isinstance(payload_length, bool)
            or not isinstance(payload_length, int)
            or not 1 <= payload_length <= 8
        ):
            raise ValueError(
                "Classic CAN payload length must be between 1 and 8"
            )

        signal = endpoint.get("signal")

        if not isinstance(signal, dict):
            raise ValueError("CAN endpoint requires a signal mapping")

        datatype = signal.get("datatype")

        if datatype not in self.SUPPORTED_DATATYPES:
            raise NotImplementedError(
                f"Unsupported CAN datatype: {datatype}"
            )

        byte_length, signed = self.SUPPORTED_DATATYPES[datatype]

        byte_offset = signal.get("byte_offset", 0)

        if (
            isinstance(byte_offset, bool)
            or not isinstance(byte_offset, int)
            or byte_offset < 0
            or byte_offset + byte_length > payload_length
        ):
            raise ValueError("Invalid CAN signal byte offset")

        byte_order = signal.get("byte_order", "big_endian")

        if byte_order not in ("big_endian", "little_endian"):
            raise ValueError(
                f"Unsupported CAN byte order: {byte_order}"
            )

        scale = signal.get("scale", 1)
        offset = signal.get("offset", 0)

        if (
            isinstance(scale, bool)
            or not isinstance(scale, (int, float))
            or not math.isfinite(scale)
            or scale <= 0
        ):
            raise ValueError("CAN scale must be finite and positive")

        if (
            isinstance(offset, bool)
            or not isinstance(offset, (int, float))
            or not math.isfinite(offset)
        ):
            raise ValueError("CAN offset must be finite")

        return {
            "device": device_name,
            "connection": connection_name,
            "can_id": can_id,
            "is_extended": is_extended,
            "payload_length": payload_length,
            "datatype": datatype,
            "byte_length": byte_length,
            "signed": signed,
            "byte_offset": byte_offset,
            "byte_order": byte_order,
            "scale": scale,
            "offset": offset,
        }

    def receive_frame(self, connection_name, timeout=1.0):
        """Receive one raw CAN frame from a connection."""

        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout < 0
        ):
            raise ValueError(
                "Timeout must be a finite non-negative number"
            )

        if not self.is_connected(connection_name):
            raise ConnectionError(
                f"CAN connection is not connected: {connection_name}"
            )

        with self.locks[connection_name]:
            bus = self.buses[connection_name]

            try:
                return bus.recv(timeout=timeout)

            except (can.CanError, OSError) as error:
                self._handle_connection_error(connection_name, error)
                raise ConnectionError(
                    f"CAN receive failed: {connection_name}"
                ) from error

    def decode_frame(self, endpoint, message):
        """Decode a CAN frame for a configured endpoint."""

        if message is None:
            return None

        resolved = self._resolve_endpoint(endpoint)

        if message.arbitration_id != resolved["can_id"]:
            return None

        if message.is_extended_id != resolved["is_extended"]:
            return None

        if message.is_remote_frame or message.is_error_frame:
            return None

        if len(message.data) < resolved["payload_length"]:
            raise CANAdapterError(
                "Received CAN frame is shorter than configured payload"
            )

        start = resolved["byte_offset"]
        end = start + resolved["byte_length"]

        byte_order = (
            "big"
            if resolved["byte_order"] == "big_endian"
            else "little"
        )

        raw_value = int.from_bytes(
            message.data[start:end],
            byteorder=byte_order,
            signed=resolved["signed"],
        )

        return raw_value / resolved["scale"] + resolved["offset"]

    def read(self, endpoint, timeout=1.0):
        """Receive and decode the next matching CAN frame."""

        resolved = self._resolve_endpoint(endpoint)

        message = self.receive_frame(
            resolved["connection"],
            timeout,
        )

        return self.decode_frame(endpoint, message)

    def write(self, endpoint, value):
        """Encode and transmit a CAN signal."""

        resolved = self._resolve_endpoint(endpoint)

        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError("CAN value must be a finite number")

        scaled_value = (
            value - resolved["offset"]
        ) * resolved["scale"]

        raw_value = round(scaled_value)

        if not math.isclose(
            scaled_value,
            raw_value,
            rel_tol=0,
            abs_tol=1e-9,
        ):
            raise ValueError(
                "Value cannot be represented with configured scale"
            )

        minimum = (
            -(2 ** (resolved["byte_length"] * 8 - 1))
            if resolved["signed"]
            else 0
        )

        maximum = (
            2 ** (
                resolved["byte_length"] * 8
                - (1 if resolved["signed"] else 0)
            )
        ) - 1

        if not minimum <= raw_value <= maximum:
            raise ValueError(
                f"Value exceeds {resolved['datatype']} range"
            )

        payload = bytearray(resolved["payload_length"])

        byte_order = (
            "big"
            if resolved["byte_order"] == "big_endian"
            else "little"
        )

        start = resolved["byte_offset"]
        end = start + resolved["byte_length"]

        payload[start:end] = raw_value.to_bytes(
            resolved["byte_length"],
            byteorder=byte_order,
            signed=resolved["signed"],
        )

        message = can.Message(
            arbitration_id=resolved["can_id"],
            data=bytes(payload),
            is_extended_id=resolved["is_extended"],
        )

        connection_name = resolved["connection"]

        with self.locks[connection_name]:
            bus = self.buses[connection_name]

            try:
                bus.send(message, timeout=1.0)

            except (can.CanError, OSError) as error:
                self._handle_connection_error(
                    connection_name,
                    error,
                )
                raise ConnectionError(
                    f"CAN transmission failed: {connection_name}"
                ) from error

        logger.debug(
            "CAN transmitted: device=%s id=0x%X value=%s",
            resolved["device"],
            resolved["can_id"],
            value,
        )

        return True

    def _handle_connection_error(self, connection_name, error):
        logger.error(
            "CAN connection error on %s: %s",
            connection_name,
            error,
        )

        self.close(connection_name)

    def close(self, connection_name=None):
        """Close one CAN connection or all connections."""

        names = (
            [connection_name]
            if connection_name is not None
            else list(self.connections)
        )

        for name in names:
            if name not in self.connections:
                raise KeyError(f"Unknown CAN connection: {name}")

            with self.locks[name]:
                bus = self.buses[name]

                if bus is not None:
                    try:
                        bus.shutdown()
                    except (can.CanError, OSError) as error:
                        logger.warning(
                            "Error closing CAN connection %s: %s",
                            name,
                            error,
                        )

                self.buses[name] = None
                self.connected[name] = False

        logger.info("CAN adapter stopped")

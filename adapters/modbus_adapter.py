
import math
import threading

from pymodbus.client import ModbusSerialClient
from pymodbus.exceptions import ModbusException, ConnectionException


class ModbusAdapterError(Exception):
    """Raised when the Modbus adapter encounters an error."""


class ModbusAdapter:
    """
    Route-based Modbus RTU adapter.

    Supports:
    - Multiple Modbus RTU connections.
    - Multiple slave devices per connection.
    - Holding and input register reads.
    - Holding register writes.
    - uint8, uint16 and int16 values.
    - Engineering value scaling and offsets.
    - Write verification.
    """

    SUPPORTED_DATATYPES = {
        "uint8",
        "uint16",
        "int16",
    }

    def __init__(self, config):
        self.config = config

        self.clients = {}
        self.connected = {}
        self.locks = {}

        self.devices = {}

        # Register every Modbus connection.
        for name, settings in config["connections"].items():
            if settings["protocol"] != "modbus_rtu":
                continue

            client = ModbusSerialClient(
                port=settings["port"],
                baudrate=settings["baudrate"],
                parity=settings["parity"],
                stopbits=settings["stopbits"],
                bytesize=settings["bytesize"],
                timeout=settings["timeout_ms"] / 1000,
                retries=settings["retries"],
            )

            self.clients[name] = client
            self.connected[name] = False
            self.locks[name] = threading.RLock()

        # Associate Modbus devices with their connections.
        for name, settings in config["devices"].items():
            connection = settings["connection"]

            if connection in self.clients:
                self.devices[name] = {
                    "connection": connection,
                    "slave_id": settings["slave_id"],
                }

        if not self.clients:
            raise ValueError("No Modbus RTU connections configured")

        if not self.devices:
            raise ValueError("No Modbus devices configured")

    # ---------------------------------------------------------
    # CONNECTION MANAGEMENT
    # ---------------------------------------------------------

    def connect(self, connection_name=None):
        """
        Connect one Modbus connection or all configured connections.

        Returns:
            bool: True if all attempted connections succeeded.
        """

        if connection_name is not None:
            if connection_name not in self.clients:
                raise ValueError(
                    f"Unknown Modbus connection: {connection_name}"
                )

            return self._connect_one(connection_name)

        results = []

        for name in self.clients:
            results.append(self._connect_one(name))

        return all(results)

    def _connect_one(self, name):
        client = self.clients[name]

        with self.locks[name]:
            try:
                if self.connected[name]:
                    return True

                if client.connect():
                    self.connected[name] = True
                    print(f"Modbus connection established: {name}")
                    return True

                self.connected[name] = False
                print(f"Modbus connection failed: {name}")
                return False

            except (OSError, ModbusException) as error:
                self.connected[name] = False
                print(f"Modbus connection error ({name}): {error}")
                return False

    def is_connected(self, connection_name):
        if connection_name not in self.connected:
            raise ValueError(
                f"Unknown Modbus connection: {connection_name}"
            )

        return self.connected[connection_name]

    # ---------------------------------------------------------
    # ENDPOINT RESOLUTION
    # ---------------------------------------------------------

    def _resolve_endpoint(self, endpoint):
        if not isinstance(endpoint, dict):
            raise ValueError("Endpoint must be a mapping")

        device_name = endpoint.get("device")

        if device_name not in self.devices:
            raise ValueError(
                f"Unknown Modbus device: {device_name}"
            )

        device = self.devices[device_name]
        connection_name = device["connection"]

        if not self.connected[connection_name]:
            raise ConnectionError(
                f"Modbus connection is unavailable: {connection_name}"
            )

        register_type = endpoint.get("register_type")

        if register_type not in (
            "holding_register",
            "input_register",
        ):
            raise ValueError(
                f"Unsupported register type: {register_type}"
            )

        address = endpoint.get("address")

        if (
            type(address) is not int
            or not 0 <= address <= 65535
        ):
            raise ValueError(f"Invalid Modbus address: {address}")

        datatype = endpoint.get("datatype")

        if datatype not in self.SUPPORTED_DATATYPES:
            raise NotImplementedError(
                f"Modbus datatype not yet supported: {datatype}"
            )

        scale = endpoint.get("scale", 1)
        offset = endpoint.get("offset", 0)

        self._validate_number(scale, "scale")
        self._validate_number(offset, "offset")

        if scale == 0:
            raise ValueError("Scale cannot be zero")

        return {
            "device": device_name,
            "connection": connection_name,
            "slave_id": device["slave_id"],
            "address": address,
            "register_type": register_type,
            "datatype": datatype,
            "scale": scale,
            "offset": offset,
        }

    @staticmethod
    def _validate_number(value, name):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError(f"Invalid {name}: {value}")

    # ---------------------------------------------------------
    # REGISTER DECODING AND ENCODING
    # ---------------------------------------------------------

    @staticmethod
    def _decode_register(raw, datatype):
        if (
            type(raw) is not int
            or not 0 <= raw <= 65535
        ):
            raise ValueError(f"Invalid register value: {raw}")

        if datatype == "uint8":
            if raw > 255:
                raise ValueError(
                    f"Register value exceeds uint8 range: {raw}"
                )
            return raw

        if datatype == "uint16":
            return raw

        if datatype == "int16":
            return raw - 65536 if raw >= 32768 else raw

        raise NotImplementedError(
            f"Unsupported datatype: {datatype}"
        )

    @staticmethod
    def _encode_register(value, datatype):
        ranges = {
            "uint8": (0, 255),
            "uint16": (0, 65535),
            "int16": (-32768, 32767),
        }

        if datatype not in ranges:
            raise NotImplementedError(
                f"Unsupported datatype: {datatype}"
            )

        minimum, maximum = ranges[datatype]

        if not minimum <= value <= maximum:
            raise ValueError(
                f"{datatype} value out of range: {value}"
            )

        if datatype == "int16" and value < 0:
            return value + 65536

        return value

    # ---------------------------------------------------------
    # READ
    # ---------------------------------------------------------

    def read(self, endpoint):
        """
        Read a Modbus endpoint and return its engineering value.

        Engineering value = raw register / scale + offset
        """

        mapping = self._resolve_endpoint(endpoint)

        connection_name = mapping["connection"]
        client = self.clients[connection_name]

        with self.locks[connection_name]:
            try:
                if mapping["register_type"] == "holding_register":
                    response = client.read_holding_registers(
                        address=mapping["address"],
                        count=1,
                        device_id=mapping["slave_id"],
                    )
                else:
                    response = client.read_input_registers(
                        address=mapping["address"],
                        count=1,
                        device_id=mapping["slave_id"],
                    )

                if response is None or response.isError():
                    raise ModbusAdapterError(
                        f"Modbus read failed: {response}"
                    )

                if (
                    not hasattr(response, "registers")
                    or len(response.registers) != 1
                ):
                    raise ModbusAdapterError(
                        "Invalid Modbus read response"
                    )

                raw = self._decode_register(
                    response.registers[0],
                    mapping["datatype"],
                )

                return raw / mapping["scale"] + mapping["offset"]

            except (ConnectionException, OSError) as error:
                self._handle_connection_error(connection_name)
                raise ConnectionError(
                    f"Modbus communication failed: {error}"
                ) from error

            except ModbusException as error:
                self._handle_connection_error(connection_name)
                raise ModbusAdapterError(
                    f"Modbus protocol error: {error}"
                ) from error

    # ---------------------------------------------------------
    # WRITE
    # ---------------------------------------------------------

    def write(self, endpoint, value):
        """
        Write an engineering value to a Modbus holding register.

        Raw register = (engineering value - offset) * scale

        The write is verified by reading the register back.
        """

        mapping = self._resolve_endpoint(endpoint)

        if mapping["register_type"] != "holding_register":
            raise PermissionError(
                "Cannot write to a Modbus input register"
            )

        self._validate_number(value, "write value")

        scaled_value = (
            value - mapping["offset"]
        ) * mapping["scale"]

        self._validate_number(scaled_value, "scaled value")

        register_value = round(scaled_value)

        if not math.isclose(
            scaled_value,
            register_value,
            rel_tol=0,
            abs_tol=1e-9,
        ):
            raise ValueError(
                f"Value {value} cannot be represented "
                f"with scale {mapping['scale']}"
            )

        raw = self._encode_register(
            register_value,
            mapping["datatype"],
        )

        connection_name = mapping["connection"]
        client = self.clients[connection_name]

        with self.locks[connection_name]:
            try:
                response = client.write_register(
                    address=mapping["address"],
                    value=raw,
                    device_id=mapping["slave_id"],
                )

                if response is None or response.isError():
                    raise ModbusAdapterError(
                        f"Modbus write failed: {response}"
                    )

                # Verify the register by reading it back.
                verification = client.read_holding_registers(
                    address=mapping["address"],
                    count=1,
                    device_id=mapping["slave_id"],
                )

                if (
                    verification is None
                    or verification.isError()
                    or not hasattr(verification, "registers")
                    or len(verification.registers) != 1
                ):
                    raise ModbusAdapterError(
                        "Modbus write verification failed"
                    )

                actual = verification.registers[0]

                if actual != raw:
                    raise ModbusAdapterError(
                        f"Write mismatch: expected {raw}, got {actual}"
                    )

                print(
                    f"Modbus write verified: "
                    f"{mapping['device']} "
                    f"register {mapping['address']} = {value}"
                )

                return True

            except (ConnectionException, OSError) as error:
                self._handle_connection_error(connection_name)
                raise ConnectionError(
                    f"Modbus write communication failed: {error}"
                ) from error

            except ModbusException as error:
                self._handle_connection_error(connection_name)
                raise ModbusAdapterError(
                    f"Modbus write protocol error: {error}"
                ) from error

    # ---------------------------------------------------------
    # ERROR HANDLING
    # ---------------------------------------------------------

    def _handle_connection_error(self, connection_name):
        self.connected[connection_name] = False

        try:
            self.clients[connection_name].close()
        except OSError:
            pass

        print(
            f"Modbus connection marked unavailable: "
            f"{connection_name}"
        )

    # ---------------------------------------------------------
    # SHUTDOWN
    # ---------------------------------------------------------

    def close(self):
        for name, client in self.clients.items():
            with self.locks[name]:
                try:
                    client.close()
                finally:
                    self.connected[name] = False

        print("Modbus adapter stopped")

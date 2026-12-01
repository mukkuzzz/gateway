import math
import time

from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException, ConnectionException


class ModbusAdapter:
    def __init__(self, table, config):
        self.table = table
        self.config = config
        self.connected = False

        self.client = ModbusTcpClient(
            "127.0.0.1",
            port=5020
        )

        self.mappings = []

        for name, settings in config["points"].items():
            mapping = settings.get("modbus")

            if mapping and mapping["type"] == "holding_register":
                self.mappings.append((name, mapping))

        if not self.mappings:
            raise ValueError("No Modbus holding register mappings found")

        self.start_address = min(
            mapping["address"] for _, mapping in self.mappings
        )

        end_address = max(
            mapping["address"] for _, mapping in self.mappings
        )

        self.count = end_address - self.start_address + 1

    def connect(self):
        if self.client.connect():
            self.connected = True
            print("Modbus adapter connected")
            return True

        self.connected = False
        raise ConnectionError("Modbus connection failed")

    def write_point(self, name, value):
        # Find the point and enforce its write permission.
        point = self.table.get(name)

        if not point.writable:
            raise PermissionError(f"{name} is read-only")

        # Find its Modbus mapping.
        mapping = next(
            (
                item for point_name, item in self.mappings
                if point_name == name
            ),
            None,
        )

        if mapping is None:
            raise ValueError(f"No Modbus mapping for {name}")

        if not self.connected:
            raise ConnectionError("Modbus adapter is not connected")

        # Validate the requested engineering value.
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError("Value must be a finite number")

        scale = mapping.get("scale", 1)

        if (
            isinstance(scale, bool)
            or not isinstance(scale, (int, float))
            or not math.isfinite(scale)
            or scale <= 0
        ):
            raise ValueError(f"Invalid scale: {scale}")

        scaled_value = value * scale
        register_value = round(scaled_value)

        # Reject values that cannot be represented at this scale.
        if not math.isclose(
            scaled_value, register_value, rel_tol=0, abs_tol=1e-9
        ):
            raise ValueError(
                f"{value} cannot be represented with scale {scale}"
            )

        if not 0 <= register_value <= 65535:
            raise ValueError(
                f"Value outside unsigned 16-bit range: {register_value}"
            )

        address = mapping["address"]

        try:
            # Send the write request.
            response = self.client.write_register(
                address=address,
                value=register_value,
                device_id=1,
            )

            if response is None or response.isError():
                print(f"Modbus write failed for {name}: {response}")
                self.table.mark_stale(name)
                return False

            # Read the register back to verify the actual stored value.
            verification = self.client.read_holding_registers(
                address=address,
                count=1,
                device_id=1,
            )

            if (
                verification is None
                or verification.isError()
                or not hasattr(verification, "registers")
                or len(verification.registers) != 1
            ):
                print(f"Write verification failed for {name}")
                self.table.mark_stale(name)
                return False

            actual_value = verification.registers[0]

            if actual_value != register_value:
                print(
                    f"Write mismatch for {name}: "
                    f"expected {register_value}, got {actual_value}"
                )
                self.table.mark_stale(name)
                return False

            print(
                f"Write verified: {name} = {value} "
                f"(register {address} = {register_value})"
            )

            # Do not update the point table here.
            # The normal polling cycle will read the confirmed value.
            return True

        except (ConnectionException, ModbusException) as error:
            print(f"Modbus write communication error: {error}")

            self.connected = False
            self.client.close()
            self.table.mark_stale(name)
            return False


    def poll_once(self):
        try:
            response = self.client.read_holding_registers(
                address=self.start_address,
                count=self.count,
                device_id=1,
            )

            # Check for Modbus protocol errors.
            if response is None or response.isError():
                print("Modbus read error:", response)

                for name, _ in self.mappings:
                    self.table.mark_stale(name)

                return

            # Validate the complete response before updating any point.
            if (
                not hasattr(response, "registers")
                or len(response.registers) != self.count
            ):
                received = (
                    len(response.registers)
                    if hasattr(response, "registers")
                    else 0
                )

                print(
                    f"Invalid Modbus response: expected "
                    f"{self.count} registers, received {received}"
                )

                for name, _ in self.mappings:
                    self.table.mark_stale(name)

                return

            # Decode all values before committing updates.
            decoded_values = []

            for name, mapping in self.mappings:
                address = mapping["address"]
                scale = mapping.get("scale", 1)

                raw = response.registers[
                    address - self.start_address
                ]

                if (
                    not isinstance(raw, int)
                    or isinstance(raw, bool)
                    or not 0 <= raw <= 65535
                ):
                    raise ValueError(
                        f"Invalid register value for {name}: {raw}"
                    )

                if not isinstance(scale, (int, float)) or scale <= 0:
                    raise ValueError(
                        f"Invalid scale for {name}: {scale}"
                    )

                value = raw / scale
                decoded_values.append((name, value))

            # Update only after every mapped value has been validated.
            for name, value in decoded_values:
                self.table.update(
                    name,
                    value,
                    source="modbus"
                )

        except (ConnectionException, ModbusException) as error:
            print("Modbus communication error:", error)

            self.connected = False
            self.client.close()

            for name, _ in self.mappings:
                self.table.mark_stale(name)

        except (ValueError, TypeError, IndexError) as error:
            print("Invalid Modbus data:", error)

            for name, _ in self.mappings:
                self.table.mark_stale(name)

    def close(self):
        self.client.close()
        self.connected = False


def main():
    from point_table import create_default_table
    from config_validator import load_and_validate_config

    config = load_and_validate_config()
    table = create_default_table()
    adapter = ModbusAdapter(table, config)

    try:
        while True:
            if not adapter.connected:
                try:
                    adapter.connect()

                except (ConnectionError, ModbusException) as error:
                    print(
                        f"Modbus unavailable: {error}. "
                        "Retrying in 2 seconds..."
                    )
                    time.sleep(2)
                    continue

            adapter.poll_once()
            print(table.snapshot())
            time.sleep(1)

    except KeyboardInterrupt:
        print("Stopping Modbus adapter")

    finally:
        adapter.close()


if __name__ == "__main__":
    main()

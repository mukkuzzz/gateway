import can

from point_table import create_default_table
from config_validator import load_and_validate_config
from adapters.can_adapter import CANAdapter


def main():
    config = load_and_validate_config()
    table = create_default_table(config)

    adapter = CANAdapter(table, config)

    # A second CAN socket listens for the transmitted command.
    receiver = can.Bus(
        interface="socketcan",
        channel="vcan0",
    )

    try:
        adapter.connect()

        print("\nTesting read-only protection")

        try:
            adapter.write_point("temperature", 30.0)
        except PermissionError as error:
            print("Correctly rejected:", error)

        print("\nTesting range validation")

        try:
            adapter.write_point("setpoint", 700.0)
        except ValueError as error:
            print("Correctly rejected:", error)

        print("\nTesting valid CAN write")

        adapter.write_point("setpoint", 30.0)

        message = receiver.recv(timeout=2.0)

        if message is None:
            raise RuntimeError("No CAN command received")

        print(f"Received CAN ID: 0x{message.arbitration_id:03X}")
        print(f"Received payload: {message.data.hex(' ')}")

        raw_value = int.from_bytes(
            message.data[0:2],
            byteorder="big",
        )

        print(f"Decoded raw value: {raw_value}")
        print(f"Engineering value: {raw_value / 100} °C")

        assert message.arbitration_id == 0x200
        assert raw_value == 3000

        print("\nCAN transmission test passed!")

        print(
            "Point table setpoint remains:",
            table.get("setpoint").value,
        )

    finally:
        adapter.close()
        receiver.shutdown()


if __name__ == "__main__":
    main()

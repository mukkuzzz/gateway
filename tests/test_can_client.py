import can
import struct

bus = can.Bus(
    interface="socketcan",
    channel="vcan0",
)

signal_names = {
    0x100: "Temperature",
    0x101: "Pressure",
    0x102: "Motor Speed",
}

try:
    print("Listening for CAN messages...\n")

    while True:
        message = bus.recv(timeout=5)

        if message is None:
            print("No CAN message received.")
            continue

        can_id = message.arbitration_id
        value = struct.unpack(">H", message.data[:2])[0]

        if can_id == 0x100:
            print(f"Temperature: {value / 100:.2f} °C")

        elif can_id == 0x101:
            print(f"Pressure: {value / 100:.2f} kPa")

        elif can_id == 0x102:
            print(f"Motor Speed: {value} RPM")

        else:
            print(f"Unknown CAN ID: {hex(can_id)}")

except KeyboardInterrupt:
    print("\nReceiver stopped.")

finally:
    bus.shutdown()

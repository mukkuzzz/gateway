import can
import struct

bus = can.Bus(
    interface="socketcan",
    channel="vcan0",
)

try:
    setpoint = 3000  # 30.00 °C

    message = can.Message(
        arbitration_id=0x200,
        data=struct.pack(">H", setpoint) + bytes(6),
        is_extended_id=False,
    )

    bus.send(message)

    print(f"Sent setpoint command: {setpoint / 100:.2f} °C")

finally:
    bus.shutdown()

import time
import random
import logging
import can
import struct

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

bus = can.Bus(interface="socketcan", channel="vcan0")

setpoint = 2500
last_update = 0


def send_sensor(can_id, value):
    data = struct.pack(">H", value) + bytes(6)

    message = can.Message(
        arbitration_id=can_id,
        data=data,
        is_extended_id=False,
    )

    bus.send(message)


try:
    logging.info("CAN simulator started on vcan0")

    while True:
        # Check for incoming control commands.
        message = bus.recv(timeout=0.1)

        if message and message.arbitration_id == 0x200:
            if len(message.data) >= 2:
                setpoint = struct.unpack(">H", message.data[:2])[0]

                logging.info(
                    "Received setpoint command: %.2f °C",
                    setpoint / 100,
                )

        # Send sensor data every two seconds.
        now = time.monotonic()

        if now - last_update >= 2:
            temperature = random.randint(2000, 4000)
            pressure = random.randint(10000, 20000)
            speed = random.randint(0, 1500)

            send_sensor(0x100, temperature)
            send_sensor(0x101, pressure)
            send_sensor(0x102, speed)

            logging.info(
                "TEMP=%.2f C | PRESSURE=%.2f kPa | SPEED=%d RPM | SETPOINT=%.2f C",
                temperature / 100,
                pressure / 100,
                speed,
                setpoint / 100,
            )

            last_update = now

except KeyboardInterrupt:
    logging.info("CAN simulator stopped")

finally:
    bus.shutdown()

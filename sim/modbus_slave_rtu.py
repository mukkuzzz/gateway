import asyncio
import logging
import random
import time

from pymodbus.server import StartAsyncSerialServer
from pymodbus.simulator import DataType, SimData, SimDevice

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

log = logging.getLogger("modbus-sim")

SERIAL_PORT = "/tmp/modbus-sim"
DEVICE_ID = 1
UPDATE_INTERVAL = 2


# Track when the sensor values were last refreshed.
last_refresh = time.monotonic()


async def update_on_read(
    function_code,
    start_address,
    address,
    count,
    current_registers,
    set_values,
):
    """Refresh simulated sensors when holding registers are read."""

    global last_refresh

    # Function code 3 = Read Holding Registers.
    # set_values is None for read requests.
    if function_code != 3 or set_values is not None:
        return None

    now = time.monotonic()

    if now - last_refresh < UPDATE_INTERVAL:
        return None

    # Only refresh if the request includes sensor registers.
    if not any(address <= reg < address + count for reg in (0, 1, 2)):
        return None

    temperature = random.randint(2000, 4000)
    pressure = random.randint(10000, 20000)
    speed = random.randint(0, 1500)

    new_values = {
        0: temperature,
        1: pressure,
        2: speed,
    }

    updated = {}

    # start_address is the address corresponding to
    # current_registers[0].
    for register, value in new_values.items():
        index = register - start_address

        if (
            address <= register < address + count
            and 0 <= index < len(current_registers)
        ):
            current_registers[index] = value
            updated[register] = value

    if updated:
        last_refresh = now

        log.info(
            "TEMP=%.2f C | PRESSURE=%.2f kPa | SPEED=%d RPM",
            updated.get(0, temperature) / 100,
            updated.get(1, pressure) / 100,
            updated.get(2, speed),
        )

    return None


def build_device():
    """Define the Modbus device and its four independent data blocks."""

    coils = [
        SimData(
            address=0,
            values=[False, True],
            datatype=DataType.BITS,
        )
    ]

    discrete_inputs = [
        SimData(
            address=0,
            values=False,
            datatype=DataType.BITS,
        )
    ]

    holding_registers = [
        SimData(
            address=0,
            values=2500,
            datatype=DataType.UINT16,
            readonly=True,
        ),
        SimData(
            address=1,
            values=10130,
            datatype=DataType.UINT16,
            readonly=True,
        ),
        SimData(
            address=2,
            values=0,
            datatype=DataType.UINT16,
            readonly=True,
        ),
        SimData(
            address=3,
            values=2500,
            datatype=DataType.UINT16,
            readonly=False,
        ),
    ]

    input_registers = [
        SimData(
            address=0,
            values=0,
            datatype=DataType.UINT16,
            readonly=True,
        )
    ]

    return SimDevice(
        id=DEVICE_ID,
        simdata=(
            coils,
            discrete_inputs,
            holding_registers,
            input_registers,
        ),
        action=update_on_read,
    )


async def main():
    device = build_device()

    log.info("Modbus RTU simulator starting")
    log.info("Serial port: %s | Device ID=%d", SERIAL_PORT, DEVICE_ID)
    log.info("HR0=Temperature | HR1=Pressure | HR2=Speed | HR3=Setpoint")
    log.info("C0=Alarm | C1=Online")

    await StartAsyncSerialServer(
        device,
        port=SERIAL_PORT,
        baudrate=9600,
        bytesize=8,
        parity="N",
        stopbits=1,
        timeout=1,
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Modbus simulator stopped")


import asyncio
import logging
import random

from bacpypes3.argparse import SimpleArgumentParser
from bacpypes3.app import Application
from bacpypes3.local.analog import (
    AnalogInputObject,
    AnalogValueObject,
)
from bacpypes3.local.cmd import Commandable

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bacnet-sim")


class CommandableAnalogValueObject(Commandable, AnalogValueObject):
    """Analog Value supporting BACnet priority-based writes."""


class BACnetSimulator:

    def __init__(self, args):
        self.app = Application.from_args(args)

        # Temperature sensor
        self.temperature = AnalogInputObject(
            objectIdentifier=("analogInput", 1),
            objectName="Temperature",
            presentValue=25.0,
            statusFlags=[0, 0, 0, 0],
            eventState="normal",
            outOfService=False,
            units="degreesCelsius",
            description="Simulated temperature sensor",
        )

        # Pressure sensor
        self.pressure = AnalogInputObject(
            objectIdentifier=("analogInput", 2),
            objectName="Pressure",
            presentValue=101.3,
            statusFlags=[0, 0, 0, 0],
            eventState="normal",
            outOfService=False,
            units="kilopascals",
            description="Simulated pressure sensor",
        )

        # Motor speed sensor
        self.speed = AnalogInputObject(
            objectIdentifier=("analogInput", 3),
            objectName="Motor Speed",
            presentValue=0.0,
            statusFlags=[0, 0, 0, 0],
            eventState="normal",
            outOfService=False,
            units="revolutionsPerMinute",
            description="Simulated motor speed",
        )

        # Writable temperature setpoint
        self.setpoint = CommandableAnalogValueObject(
            objectIdentifier=("analogValue", 1),
            objectName="Temperature Setpoint",
            presentValue=25.0,
            statusFlags=[0, 0, 0, 0],
            units="degreesCelsius",
            description="Writable temperature setpoint",
        )

        for obj in (
            self.temperature,
            self.pressure,
            self.speed,
            self.setpoint,
        ):
            self.app.add_object(obj)

        log.info("BACnet objects registered")

    async def update_sensors(self):
        while True:
            self.temperature.presentValue = round(
                random.uniform(20.0, 40.0), 2
            )
            self.pressure.presentValue = round(
                random.uniform(100.0, 200.0), 2
            )
            self.speed.presentValue = float(
                random.randint(0, 1500)
            )

            log.info(
                "TEMP=%.2f C | PRESSURE=%.2f kPa | "
                "SPEED=%.0f RPM | SETPOINT=%.2f C",
                self.temperature.presentValue,
                self.pressure.presentValue,
                self.speed.presentValue,
                self.setpoint.presentValue,
            )

            await asyncio.sleep(2)


async def main():
    parser = SimpleArgumentParser()
    args = parser.parse_args()

    simulator = BACnetSimulator(args)

    log.info("BACnet/IP simulator started")
    log.info("Device instance: %s", args.instance)
    log.info("Objects: AI1, AI2, AI3, AV1")

    try:
        await simulator.update_sensors()
    finally:
        simulator.app.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("BACnet simulator stopped")

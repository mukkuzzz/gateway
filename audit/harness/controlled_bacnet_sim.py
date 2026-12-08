#!/usr/bin/env python3
"""Audit-owned BACnet/IP simulator built from the repository simulator classes.

The simulator exposes controllable AI1/AI2/AI3 and commandable AV1/AV2 objects
on a real BACnet/IP socket.  Production code is not modified.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
import sys

sys.path.insert(0, str(ROOT))

from bacpypes3.argparse import SimpleArgumentParser  # noqa: E402

from sim.bacnet_device import (  # noqa: E402
    BACnetSimulator,
    CommandableAnalogValueObject,
)


class ControlledBACnetSimulator:
    def __init__(self, address: str, instance: int = 1001):
        self.address = address
        self.instance = instance
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.thread = threading.Thread(
            target=self._worker,
            name="audit-bacnet-simulator",
            daemon=True,
        )
        self.sim: BACnetSimulator | None = None
        self.motor_speed: CommandableAnalogValueObject | None = None
        self.modbus_destination: CommandableAnalogValueObject | None = None
        self.error: BaseException | None = None

    def _worker(self) -> None:
        asyncio.set_event_loop(self.loop)

        async def create():
            parser = SimpleArgumentParser()
            args = parser.parse_args(
                [
                    "--name",
                    "Audit-Controlled-BACnet-Simulator",
                    "--instance",
                    str(self.instance),
                    "--address",
                    self.address,
                ]
            )
            sim = BACnetSimulator(args)
            motor_speed = CommandableAnalogValueObject(
                objectIdentifier=("analogValue", 2),
                objectName="Audit Motor Speed Destination",
                presentValue=0.0,
                statusFlags=[0, 0, 0, 0],
                units="revolutionsPerMinute",
                description="Audit destination for CAN motor speed",
            )
            modbus_destination = CommandableAnalogValueObject(
                objectIdentifier=("analogValue", 3),
                objectName="Audit Modbus Destination",
                presentValue=0.0,
                statusFlags=[0, 0, 0, 0],
                units="percent",
                description="Audit destination for Modbus source values",
            )
            sim.app.add_object(motor_speed)
            sim.app.add_object(modbus_destination)
            self.sim = sim
            self.motor_speed = motor_speed
            self.modbus_destination = modbus_destination
            self.ready.set()
            await asyncio.Event().wait()

        try:
            self.loop.run_until_complete(create())
        except BaseException as exc:  # noqa: BLE001
            self.error = exc
            self.ready.set()
        finally:
            pending = asyncio.all_tasks(self.loop)
            for task in pending:
                task.cancel()
            if pending:
                self.loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
            self.loop.close()

    def start(self, timeout: float = 10.0) -> None:
        self.thread.start()
        if not self.ready.wait(timeout=timeout):
            raise RuntimeError("controlled BACnet simulator failed to start")
        if self.error is not None:
            raise RuntimeError(f"controlled BACnet simulator error: {self.error!r}")

    def set_ai(self, instance: int, value: float) -> None:
        assert self.sim is not None
        mapping = {
            1: self.sim.temperature,
            2: self.sim.pressure,
            3: self.sim.speed,
        }
        mapping[instance].presentValue = float(value)

    def set_av(self, instance: int, value: float) -> None:
        assert self.sim is not None
        if instance == 1:
            self.sim.setpoint.presentValue = float(value)
        elif instance == 2:
            assert self.motor_speed is not None
            self.motor_speed.presentValue = float(value)
        elif instance == 3:
            assert self.modbus_destination is not None
            self.modbus_destination.presentValue = float(value)
        else:
            raise KeyError(instance)

    def get_av(self, instance: int) -> float:
        assert self.sim is not None
        if instance == 1:
            return float(self.sim.setpoint.presentValue)
        if instance == 2:
            assert self.motor_speed is not None
            return float(self.motor_speed.presentValue)
        if instance == 3:
            assert self.modbus_destination is not None
            return float(self.modbus_destination.presentValue)
        raise KeyError(instance)

    def close(self) -> None:
        if self.loop.is_running():

            async def shutdown():
                if self.sim is not None:
                    self.sim.app.close()
                await asyncio.sleep(0)

            try:
                future = asyncio.run_coroutine_threadsafe(shutdown(), self.loop)
                future.result(timeout=5)
            except Exception:
                pass
            self.loop.call_soon_threadsafe(self.loop.stop)
        if self.thread.is_alive():
            self.thread.join(timeout=5)

#!/usr/bin/env python3
"""Audit-owned Modbus RTU slave with an inspectable/controllable register bank.

This is a test fixture, not production code.  It uses pymodbus' real serial
server and exposes the exact register contents over an in-process bank so the
audit can set source values and independently inspect destination writes.
"""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path

from pymodbus.server import ModbusSerialServer
from pymodbus.simulator import DataType, SimData, SimDevice

ROOT = Path(__file__).resolve().parents[2]


class RegisterBank:
    def __init__(self, holding_count: int = 32, input_count: int = 32):
        self.holding = [0] * holding_count
        self.input = [0] * input_count
        self.lock = threading.RLock()

    def set_holding(self, address: int, value: int) -> None:
        with self.lock:
            self.holding[address] = int(value)

    def get_holding(self, address: int) -> int:
        with self.lock:
            return self.holding[address]

    def set_input(self, address: int, value: int) -> None:
        with self.lock:
            self.input[address] = int(value)

    def get_input(self, address: int) -> int:
        with self.lock:
            return self.input[address]

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "holding": list(self.holding),
                "input": list(self.input),
            }


class ControlledModbusSlave:
    """Run a real Modbus RTU serial server in a background event loop."""

    def __init__(
        self,
        port: str,
        device_id: int = 1,
        holding_count: int = 32,
        input_count: int = 32,
    ):
        self.port = port
        self.device_id = device_id
        self.bank = RegisterBank(holding_count, input_count)
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.thread = threading.Thread(
            target=self._worker,
            name="audit-modbus-slave",
            daemon=True,
        )
        self.server: ModbusSerialServer | None = None
        self.error: BaseException | None = None

    def _device(self) -> SimDevice:
        coils = [SimData(address=0, values=False, datatype=DataType.BITS)]
        discrete = [SimData(address=0, values=False, datatype=DataType.BITS)]
        holding = [
            SimData(
                address=0,
                count=len(self.bank.holding),
                values=0,
                datatype=DataType.UINT16,
                readonly=False,
            )
        ]
        inputs = [
            SimData(
                address=0,
                count=len(self.bank.input),
                values=0,
                datatype=DataType.UINT16,
                readonly=True,
            )
        ]
        return SimDevice(
            id=self.device_id,
            simdata=(coils, discrete, holding, inputs),
            action=self._action,
        )

    async def _action(
        self,
        function_code,
        start_address,
        address,
        count,
        current_registers,
        set_values,
    ):
        # Function codes 3/6/16 target holding registers; 4 targets input
        # registers.  Mirror the complete block so values changed by the audit
        # become visible to the next request.
        offset = address - start_address
        with self.bank.lock:
            if function_code in (3, 6, 16):
                if set_values is not None:
                    for index, value in enumerate(set_values):
                        self.bank.holding[address + index] = int(value)
                for index in range(count):
                    current_registers[offset + index] = self.bank.holding[
                        address + index
                    ]
            elif function_code == 4:
                for index in range(count):
                    current_registers[offset + index] = self.bank.input[
                        address + index
                    ]
        return None

    def _worker(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._serve())
        except BaseException as exc:  # noqa: BLE001
            self.error = exc
        finally:
            pending = asyncio.all_tasks(self.loop)
            for task in pending:
                task.cancel()
            if pending:
                self.loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
            self.loop.close()

    async def _serve(self) -> None:
        self.server = ModbusSerialServer(
            self._device(),
            port=self.port,
            baudrate=9600,
            bytesize=8,
            parity="N",
            stopbits=1,
            timeout=1,
        )
        await self.server.listen()
        self.ready.set()
        await self.server.serving

    def start(self, timeout: float = 10.0) -> None:
        self.thread.start()
        if not self.ready.wait(timeout=timeout):
            raise RuntimeError(f"controlled Modbus slave failed to start: {self.error!r}")
        if self.error is not None:
            raise RuntimeError(f"controlled Modbus slave error: {self.error!r}")

    def stop(self) -> None:
        if self.server is not None and self.loop.is_running():
            try:
                future = asyncio.run_coroutine_threadsafe(
                    self.server.shutdown(), self.loop
                )
                future.result(timeout=5)
            except Exception:
                pass
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        if self.thread.is_alive():
            self.thread.join(timeout=5)


if __name__ == "__main__":
    import sys

    slave = ControlledModbusSlave("/tmp/controlled-modbus")
    slave.start()
    print("controlled slave running on /tmp/controlled-modbus")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        slave.stop()

import asyncio
import logging
import math
import threading
from concurrent.futures import TimeoutError as FutureTimeoutError

from bacpypes3.argparse import SimpleArgumentParser
from bacpypes3.app import Application


logger = logging.getLogger("bacnet-adapter")


class BACnetAdapter:
    def __init__(
        self,
        table,
        config,
        remote_address="172.22.16.55:47808",
        local_address="172.22.16.55/22:47809",
        device_instance=1002,
        request_timeout=5.0,
    ):
        self.table = table
        self.config = config

        self.remote_address = remote_address
        self.local_address = local_address
        self.device_instance = device_instance
        self.request_timeout = request_timeout

        self.app = None
        self.connected = False

        self.loop = None
        self.loop_thread = None
        self.loop_ready = threading.Event()

        self.mappings = {}

        for name, settings in config["points"].items():
            mapping = settings.get("bacnet")

            if mapping:
                object_type = mapping["object_type"]
                instance = mapping["instance"]
                prop = mapping["property"]

                self.mappings[name] = {
                    "object_id": f"{object_type},{instance}",
                    "property": prop,
                }

        if not self.mappings:
            raise ValueError("No BACnet point mappings configured")

    def _loop_worker(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        self.loop = loop
        self.loop_ready.set()

        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)

            for task in pending:
                task.cancel()

            if pending:
                loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )

            loop.close()
            self.loop = None

    def _start_loop(self):
        if self.loop_thread and self.loop_thread.is_alive():
            return

        self.loop_ready.clear()

        self.loop_thread = threading.Thread(
            target=self._loop_worker,
            name="BACnet-asyncio",
            daemon=True,
        )
        self.loop_thread.start()

        if not self.loop_ready.wait(timeout=5):
            raise RuntimeError("BACnet asyncio loop failed to start")

    def _run_async(self, coroutine, timeout):
        if not self.loop or not self.loop.is_running():
            coroutine.close()
            raise RuntimeError("BACnet event loop is not running")

        future = asyncio.run_coroutine_threadsafe(
            coroutine,
            self.loop,
        )

        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError:
            future.cancel()
            raise TimeoutError("BACnet operation timed out")

    async def _initialize(self):
        parser = SimpleArgumentParser()

        args = parser.parse_args([
            "--name", "Gateway-BACnet-Client",
            "--instance", str(self.device_instance),
            "--address", self.local_address,
        ])

        self.app = Application.from_args(args)

        # Test communication with the first configured BACnet object.
        first_mapping = next(iter(self.mappings.values()))

        value = await asyncio.wait_for(
            self.app.read_property(
                self.remote_address,
                first_mapping["object_id"],
                first_mapping["property"],
            ),
            timeout=self.request_timeout,
        )

        self._numeric_value(value)

    @staticmethod
    def _numeric_value(value):
        if isinstance(value, bool):
            raise ValueError("BACnet returned a boolean instead of a number")

        try:
            number = float(value)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"BACnet returned a non-numeric value: {value!r}"
            ) from error

        if not math.isfinite(number):
            raise ValueError("BACnet returned a non-finite value")

        return number

    async def _poll_async(self):
        values = {}

        # Read all values before updating the shared point table.
        for name, mapping in self.mappings.items():
            raw_value = await asyncio.wait_for(
                self.app.read_property(
                    self.remote_address,
                    mapping["object_id"],
                    mapping["property"],
                ),
                timeout=self.request_timeout,
            )

            values[name] = self._numeric_value(raw_value)

        return values

    def connect(self):
        if self.connected:
            return True

        logger.info("Connecting BACnet client to %s", self.remote_address)

        self._start_loop()

        try:
            self._run_async(
                self._initialize(),
                timeout=self.request_timeout + 5,
            )

            self.connected = True
            logger.info(
                "BACnet adapter connected to %s",
                self.remote_address,
            )
            return True

        except Exception:
            logger.exception("BACnet connection failed")
            self.close()
            raise

    def poll_once(self):
        if not self.connected or not self.app:
            raise ConnectionError("BACnet adapter is not connected")

        try:
            values = self._run_async(
                self._poll_async(),
                timeout=(
                    self.request_timeout * len(self.mappings) + 5
                ),
            )

            for name, value in values.items():
                self.table.update(
                    name,
                    value,
                    source="bacnet",
                )

            return values

        except Exception:
            for name in self.mappings:
                self.table.mark_stale(name)

            logger.exception("BACnet polling failed")

            self.connected = False
            self.close()
            raise

    async def _write_async(self, mapping, value):
        result = await asyncio.wait_for(
            self.app.write_property(
                self.remote_address,
                mapping["object_id"],
                mapping["property"],
                value,
                priority=8,
            ),
            timeout=self.request_timeout,
        )

        # BACpypes3 returns None for a successful WriteProperty ACK.
        if result is not None:
            raise RuntimeError(
                f"BACnet write rejected or failed: {result!r}"
            )

        # Verify the command by reading the property back.
        readback = await asyncio.wait_for(
            self.app.read_property(
                self.remote_address,
                mapping["object_id"],
                mapping["property"],
            ),
            timeout=self.request_timeout,
        )

        actual = self._numeric_value(readback)

        if not math.isclose(
            actual,
            value,
            rel_tol=1e-5,
            abs_tol=1e-4,
        ):
            raise RuntimeError(
                f"BACnet write verification failed: "
                f"requested={value}, actual={actual}"
            )

        return actual

    def write_point(self, name, value):
        point = self.table.get(name)

        if point is None:
            logger.warning("Unknown point: %s", name)
            return False

        if not point.writable:
            logger.warning("Point %s is read-only", name)
            return False

        if name not in self.mappings:
            logger.warning("Point %s has no BACnet mapping", name)
            return False

        if isinstance(value, bool) or not isinstance(value, (int, float)):
            logger.warning("Invalid value for %s: %r", name, value)
            return False

        value = float(value)

        if not math.isfinite(value):
            logger.warning("Non-finite value for %s", name)
            return False

        if not self.connected or not self.app:
            logger.warning("Cannot write %s: BACnet is disconnected", name)
            return False

        try:
            actual = self._run_async(
                self._write_async(self.mappings[name], value),
                timeout=(self.request_timeout * 2) + 5,
            )

            logger.info(
                "BACnet write verified: %s = %s",
                name,
                actual,
            )

            # Do not update the point table here.
            # The next poll will publish the observed value.
            return True

        except Exception:
            logger.exception("BACnet write failed for %s", name)
            self.table.mark_stale(name)
            self.connected = False
            self.close()
            return False

    async def _shutdown_async(self):
        if self.app:
            self.app.close()
            self.app = None

    def close(self):
        if self.loop and self.loop.is_running():
            try:
                self._run_async(
                    self._shutdown_async(),
                    timeout=5,
                )
            except Exception:
                logger.exception("Error closing BACnet application")

            self.loop.call_soon_threadsafe(self.loop.stop)

        if self.loop_thread and self.loop_thread.is_alive():
            self.loop_thread.join(timeout=5)

        self.app = None
        self.connected = False
        self.loop = None
        self.loop_thread = None

        logger.info("BACnet adapter closed")

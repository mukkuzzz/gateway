
import asyncio
import logging
import math
import threading
from concurrent.futures import TimeoutError as FutureTimeoutError

from bacpypes3.apdu import ErrorRejectAbortNack
from bacpypes3.argparse import SimpleArgumentParser
from bacpypes3.app import Application


logger = logging.getLogger("bacnet_adapter")


class BACnetAdapterError(Exception):
    """Base exception for BACnet adapter errors."""


class BACnetAdapter:
    SUPPORTED_DATATYPES = {
        "real",
        "uint8",
        "uint16",
        "int16",
    }

    def __init__(self, config, request_timeout=5.0):
        self.config = config
        self.request_timeout = request_timeout

        self.connections = {}
        self.devices = {}

        self.apps = {}
        self.connected = {}

        self.loop = None
        self.loop_thread = None
        self.loop_ready = threading.Event()

        self.lock = threading.RLock()

        for name, settings in config["connections"].items():
            if settings.get("protocol") != "bacnet_ip":
                continue

            self.connections[name] = settings
            self.apps[name] = None
            self.connected[name] = False

        for name, settings in config["devices"].items():
            connection_name = settings.get("connection")

            if connection_name in self.connections:
                self.devices[name] = {
                    "connection": connection_name,
                    "remote_address": settings.get("remote_address"),
                    "device_instance": settings.get("device_instance"),
                }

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
                    asyncio.gather(
                        *pending,
                        return_exceptions=True,
                    )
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
            raise RuntimeError(
                "BACnet asyncio loop failed to start"
            )

    def _run_async(self, coroutine, timeout):
        if not self.loop or not self.loop.is_running():
            coroutine.close()
            raise RuntimeError(
                "BACnet event loop is not running"
            )

        try:
            future = asyncio.run_coroutine_threadsafe(
                coroutine,
                self.loop,
            )
        except Exception:
            coroutine.close()
            raise

        try:
            return future.result(timeout=timeout)

        except FutureTimeoutError:
            future.cancel()
            raise TimeoutError(
                "BACnet operation timed out"
            )

    async def _initialize_connection(self, connection_name):
        settings = self.connections[connection_name]

        parser = SimpleArgumentParser()

        args = parser.parse_args([
            "--name",
            f"Gateway-BACnet-{connection_name}",
            "--instance",
            str(settings["local_device_instance"]),
            "--address",
            settings["local_address"],
        ])

        app = Application.from_args(args)
        return app

    def connect(self, connection_name=None):
        """Initialize one BACnet connection or all connections."""

        names = (
            [connection_name]
            if connection_name is not None
            else list(self.connections)
        )

        results = []

        for name in names:
            results.append(self._connect_one(name))

        return all(results)

    def _connect_one(self, connection_name):
        if connection_name not in self.connections:
            raise KeyError(
                f"Unknown BACnet connection: {connection_name}"
            )

        with self.lock:
            if self.connected[connection_name]:
                return True

            self._start_loop()

            try:
                app = self._run_async(
                    self._initialize_connection(connection_name),
                    timeout=self.request_timeout + 5,
                )

                self.apps[connection_name] = app
                self.connected[connection_name] = True

                logger.info(
                    "BACnet connection initialized: %s",
                    connection_name,
                )

                return True

            except Exception:
                logger.exception(
                    "BACnet connection initialization failed: %s",
                    connection_name,
                )

                self.apps[connection_name] = None
                self.connected[connection_name] = False
                raise

    def is_connected(self, connection_name):
        if connection_name not in self.connections:
            raise KeyError(
                f"Unknown BACnet connection: {connection_name}"
            )

        return self.connected[connection_name]

    def _resolve_endpoint(self, endpoint):
        if not isinstance(endpoint, dict):
            raise TypeError(
                "BACnet endpoint must be a dictionary"
            )

        device_name = endpoint.get("device")

        if device_name not in self.devices:
            raise KeyError(
                f"Unknown BACnet device: {device_name}"
            )

        device = self.devices[device_name]
        connection_name = device["connection"]

        if not self.connected[connection_name]:
            raise ConnectionError(
                f"BACnet connection is not initialized: "
                f"{connection_name}"
            )

        remote_address = device["remote_address"]

        if not isinstance(remote_address, str) or not remote_address:
            raise ValueError(
                f"Missing remote address for device {device_name}"
            )

        object_type = endpoint.get("object_type")
        instance = endpoint.get("object_instance")
        prop = endpoint.get("property")

        if not isinstance(object_type, str) or not object_type:
            raise ValueError("Invalid BACnet object type")

        if (
            isinstance(instance, bool)
            or not isinstance(instance, int)
            or not 0 <= instance <= 4194303
        ):
            raise ValueError(
                "BACnet object instance must be between 0 and 4194303"
            )

        if not isinstance(prop, str) or not prop:
            raise ValueError("Invalid BACnet property")

        datatype = endpoint.get("datatype", "real")

        if datatype not in self.SUPPORTED_DATATYPES:
            raise NotImplementedError(
                f"Unsupported BACnet datatype: {datatype}"
            )

        scale = endpoint.get("scale", 1)
        offset = endpoint.get("offset", 0)

        if (
            isinstance(scale, bool)
            or not isinstance(scale, (int, float))
            or not math.isfinite(scale)
            or scale <= 0
        ):
            raise ValueError(
                "BACnet scale must be finite and positive"
            )

        if (
            isinstance(offset, bool)
            or not isinstance(offset, (int, float))
            or not math.isfinite(offset)
        ):
            raise ValueError(
                "BACnet offset must be finite"
            )

        return {
            "device": device_name,
            "connection": connection_name,
            "remote_address": remote_address,
            "object_id": f"{object_type},{instance}",
            "object_type": object_type,
            "property": prop,
            "datatype": datatype,
            "scale": scale,
            "offset": offset,
        }

    @staticmethod
    def _numeric_value(value):
        if isinstance(value, bool):
            raise ValueError(
                "BACnet returned a boolean instead of a number"
            )

        try:
            number = float(value)

        except (TypeError, ValueError) as error:
            raise ValueError(
                f"BACnet returned a non-numeric value: {value!r}"
            ) from error

        if not math.isfinite(number):
            raise ValueError(
                "BACnet returned a non-finite value"
            )

        return number

    async def _read_async(self, app, resolved):
        return await asyncio.wait_for(
            app.read_property(
                resolved["remote_address"],
                resolved["object_id"],
                resolved["property"],
            ),
            timeout=self.request_timeout,
        )

    def read(self, endpoint):
        """Read and decode one BACnet route endpoint."""

        resolved = self._resolve_endpoint(endpoint)
        connection_name = resolved["connection"]
        app = self.apps[connection_name]

        try:
            raw_value = self._run_async(
                self._read_async(app, resolved),
                timeout=self.request_timeout + 2,
            )

            number = self._numeric_value(raw_value)

            return (
                number / resolved["scale"]
                + resolved["offset"]
            )

        except ErrorRejectAbortNack:
            logger.warning(
                "BACnet read rejected for %s",
                resolved["device"],
            )
            raise BACnetAdapterError(
                f"BACnet read rejected for {resolved['device']}"
            ) from None

        except Exception:
            logger.exception(
                "BACnet read failed for %s",
                resolved["device"],
            )
            self._handle_connection_error(connection_name)
            raise

    async def _write_async(self, app, resolved, raw_value):
        result = await asyncio.wait_for(
            app.write_property(
                resolved["remote_address"],
                resolved["object_id"],
                resolved["property"],
                raw_value,
                priority=8,
            ),
            timeout=self.request_timeout,
        )

        if result is not None:
            raise BACnetAdapterError(
                f"BACnet write rejected: {result!r}"
            )

        readback = await asyncio.wait_for(
            app.read_property(
                resolved["remote_address"],
                resolved["object_id"],
                resolved["property"],
            ),
            timeout=self.request_timeout,
        )

        return self._numeric_value(readback)

    def write(self, endpoint, value):
        """Encode, write and verify one BACnet route endpoint."""

        resolved = self._resolve_endpoint(endpoint)

        if resolved["object_type"] == "analog-input":
            raise PermissionError(
                "BACnet analog-input objects are read-only"
            )

        if resolved["object_type"] != "analog-value":
            raise PermissionError(
                "BACnet writes currently support analog-value objects only"
            )

        if resolved["property"] != "present-value":
            raise PermissionError(
                "BACnet writes currently support present-value only"
            )

        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError(
                "BACnet value must be a finite number"
            )

        raw_value = (
            value - resolved["offset"]
        ) * resolved["scale"]

        connection_name = resolved["connection"]
        app = self.apps[connection_name]

        try:
            actual_raw = self._run_async(
                self._write_async(
                    app,
                    resolved,
                    raw_value,
                ),
                timeout=(self.request_timeout * 2) + 5,
            )

            actual = (
                actual_raw / resolved["scale"]
                + resolved["offset"]
            )

            if not math.isclose(
                actual,
                value,
                rel_tol=1e-5,
                abs_tol=1e-4,
            ):
                raise BACnetAdapterError(
                    f"BACnet write verification failed: "
                    f"requested={value}, actual={actual}"
                )

            logger.info(
                "BACnet write verified: %s = %s",
                resolved["device"],
                actual,
            )

            return True

        except ErrorRejectAbortNack:
            logger.warning(
                "BACnet write rejected for %s",
                resolved["device"],
            )
            raise BACnetAdapterError(
                f"BACnet write rejected for {resolved['device']}"
            ) from None

        except Exception:
            logger.exception(
                "BACnet write failed for %s",
                resolved["device"],
            )
            self._handle_connection_error(connection_name)
            raise

    async def _shutdown_async(self, connection_name):
        app = self.apps[connection_name]

        if app:
            app.close()

    def _handle_connection_error(self, connection_name):
        logger.error(
            "BACnet connection marked unavailable: %s",
            connection_name,
        )

        self.close(connection_name)

    def close(self, connection_name=None):
        """Close one BACnet connection or all connections."""

        names = (
            [connection_name]
            if connection_name is not None
            else list(self.connections)
        )

        with self.lock:
            for name in names:
                if name not in self.connections:
                    raise KeyError(
                        f"Unknown BACnet connection: {name}"
                    )

                app = self.apps[name]

                if app is not None and self.loop and self.loop.is_running():
                    try:
                        self._run_async(
                            self._shutdown_async(name),
                            timeout=5,
                        )

                    except Exception:
                        logger.exception(
                            "Error closing BACnet application: %s",
                            name,
                        )

                self.apps[name] = None
                self.connected[name] = False

            if not any(self.connected.values()):
                if self.loop and self.loop.is_running():
                    self.loop.call_soon_threadsafe(
                        self.loop.stop
                    )

                if (
                    self.loop_thread
                    and self.loop_thread.is_alive()
                    and threading.current_thread() != self.loop_thread
                ):
                    self.loop_thread.join(timeout=5)

                self.loop = None
                self.loop_thread = None

        logger.info("BACnet adapter stopped")

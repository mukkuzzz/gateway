
import logging
import math
import threading

logger = logging.getLogger(__name__)


class RouteEngine:
    """Runs configured cross-protocol routes."""

    def __init__(
        self,
        config,
        adapters,
        poll_interval=0.1,
        can_timeout=0.2,
    ):
        self.config = config
        self.adapters = adapters
        self.poll_interval = poll_interval
        self.can_timeout = can_timeout

        self.connections = config["connections"]
        self.devices = config["devices"]
        self.routes = config["routes"]

        self.stop_event = threading.Event()
        self.threads = []
        self.connected_connections = set()

        self.state_lock = threading.RLock()
        self.route_locks = {
            route_name: threading.RLock()
            for route_name in self.routes
        }

        # Last observed value for each route endpoint.
        self.last_values = {}

        # Values expected to return as echoes after forwarding.
        self.pending_echoes = {}

        self.can_sources = {}

        self.poll_sources = []

        self._build_sources()

    def _endpoint_info(self, endpoint):
        device = self.devices[endpoint["device"]]
        connection_name = device["connection"]
        protocol = self.connections[connection_name]["protocol"]

        return {
            "protocol": protocol,
            "connection": connection_name,
            "endpoint": endpoint,
        }

    def _build_sources(self):
        """Build polling workers and shared CAN receivers."""

        for route_name, route in self.routes.items():

            sides = ["source"]

            if route["direction"] == "bidirectional":
                sides.append("destination")

            for side in sides:
                endpoint = route[side]
                info = self._endpoint_info(endpoint)

                descriptor = {
                    "route": route_name,
                    "side": side,
                    **info,
                }

                if info["protocol"] == "can":
                    connection = info["connection"]

                    self.can_sources.setdefault(
                        connection, []
                    ).append(descriptor)

                else:
                    self.poll_sources.append(descriptor)

    def connect(self):
        """Connect all configured protocol connections."""

        all_connected = True

        for connection_name, settings in self.connections.items():
            protocol = settings["protocol"]
            adapter = self.adapters[protocol]

            try:
                adapter.connect(connection_name)

                if adapter.is_connected(connection_name):
                    self.connected_connections.add(connection_name)

                    logger.info(
                        "Connected: %s (%s)",
                        connection_name,
                        protocol,
                    )
                else:
                    all_connected = False
                    logger.error(
                        "Connection failed: %s",
                        connection_name,
                    )

            except Exception:
                all_connected = False
                logger.exception(
                    "Could not connect: %s",
                    connection_name,
                )

        return all_connected

    def start(self):
        """Connect adapters and start route workers."""

        if self.threads:
            raise RuntimeError("Route engine is already running")

        self.stop_event.clear()

        self.connect()

        # One receiver thread per CAN connection.
        for connection_name, sources in self.can_sources.items():

            if connection_name not in self.connected_connections:
                continue

            thread = threading.Thread(
                target=self._can_worker,
                args=(connection_name, sources),
                name=f"can-{connection_name}",
                daemon=True,
            )

            self.threads.append(thread)
            thread.start()

        # One polling worker per non-CAN route endpoint.
        for descriptor in self.poll_sources:

            if descriptor["connection"] not in self.connected_connections:
                continue

            thread = threading.Thread(
                target=self._poll_worker,
                args=(descriptor,),
                name=(
                    f"route-{descriptor['route']}-"
                    f"{descriptor['side']}"
                ),
                daemon=True,
            )

            self.threads.append(thread)
            thread.start()

        logger.info(
            "Route engine started with %d workers",
            len(self.threads),
        )

        return bool(self.threads)

    def _poll_worker(self, descriptor):
        """Continuously poll a Modbus or BACnet endpoint."""

        adapter = self.adapters[descriptor["protocol"]]
        endpoint = descriptor["endpoint"]

        while not self.stop_event.is_set():

            try:
                value = adapter.read(endpoint)

                if value is not None:
                    self._handle_value(descriptor, value)

            except Exception:
                logger.exception(
                    "Read failed: route=%s side=%s",
                    descriptor["route"],
                    descriptor["side"],
                )

            self.stop_event.wait(self.poll_interval)

    def _can_worker(self, connection_name, sources):
        """Receive each CAN frame once and dispatch it to routes."""

        adapter = self.adapters["can"]

        while not self.stop_event.is_set():

            try:
                message = adapter.receive_frame(
                    connection_name,
                    timeout=self.can_timeout,
                )

                if message is None:
                    continue

                for descriptor in sources:

                    try:
                        value = adapter.decode_frame(
                            descriptor["endpoint"],
                            message,
                        )

                        if value is not None:
                            self._handle_value(
                                descriptor,
                                value,
                            )

                    except Exception:
                        logger.exception(
                            "CAN decode failed: route=%s",
                            descriptor["route"],
                        )

            except Exception:
                logger.exception(
                    "CAN receiver failed: %s",
                    connection_name,
                )

                self.stop_event.wait(self.poll_interval)

    @staticmethod
    def _same_value(first, second):
        try:
            return math.isclose(
                float(first),
                float(second),
                rel_tol=1e-9,
                abs_tol=1e-9,
            )
        except (TypeError, ValueError):
            return first == second

    def _handle_value(self, descriptor, value):
        """Process a received value and forward it if necessary."""

        route_name = descriptor["route"]
        side = descriptor["side"]

        route = self.routes[route_name]
        state_key = (route_name, side)

        destination_side = (
            "destination" if side == "source" else "source"
        )

        destination = route[destination_side]
        destination_key = (route_name, destination_side)

        destination_info = self._endpoint_info(destination)
        adapter = self.adapters[destination_info["protocol"]]

        with self.route_locks[route_name]:

            with self.state_lock:

                if state_key not in self.last_values:
                    self.last_values[state_key] = value

                    if route["direction"] == "bidirectional":
                        logger.debug(
                            "Established baseline: %s %s = %s",
                            route_name,
                            side,
                            value,
                        )
                        return

                else:
                    previous = self.last_values[state_key]

                    if self._same_value(previous, value):
                        return

                    self.last_values[state_key] = value

                expected_echo = self.pending_echoes.get(state_key)

                if (
                    expected_echo is not None
                    and self._same_value(expected_echo, value)
                ):
                    del self.pending_echoes[state_key]

                    logger.debug(
                        "Suppressed route echo: %s %s",
                        route_name,
                        side,
                    )
                    return

                if route["direction"] == "bidirectional":
                    self.pending_echoes[destination_key] = value

            try:
                adapter.write(destination, value)

                logger.info(
                    "Forwarded route=%s %s->%s value=%s",
                    route_name,
                    side,
                    destination_side,
                    value,
                )

            except Exception:
                with self.state_lock:
                    if (
                        self.pending_echoes.get(destination_key)
                        is not None
                        and self._same_value(
                            self.pending_echoes[destination_key],
                            value,
                        )
                    ):
                        del self.pending_echoes[destination_key]

                logger.exception(
                    "Write failed: route=%s destination=%s",
                    route_name,
                    destination_side,
                )


    def stop(self):
        """Stop workers and close connected adapters."""

        self.stop_event.set()

        for thread in self.threads:
            thread.join(timeout=2.0)

        self.threads.clear()

        # Modbus close() closes all its configured connections.
        modbus = self.adapters.get("modbus_rtu")

        if modbus is not None and any(
            self.connections[name]["protocol"] == "modbus_rtu"
            for name in self.connected_connections
        ):
            try:
                modbus.close()
            except Exception:
                logger.exception("Error closing Modbus adapter")

        # CAN and BACnet support per-connection close.
        for connection_name in list(self.connected_connections):

            protocol = self.connections[connection_name]["protocol"]

            if protocol == "modbus_rtu":
                continue

            try:
                self.adapters[protocol].close(connection_name)
            except Exception:
                logger.exception(
                    "Error closing connection: %s",
                    connection_name,
                )

        self.connected_connections.clear()

        logger.info("Route engine stopped")

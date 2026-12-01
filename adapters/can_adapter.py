
import logging
import math
import time

import can


logger = logging.getLogger("can_adapter")


class CANAdapter:
    def __init__(self, table, config, channel="vcan0", stale_after=3.0):
        self.table = table
        self.channel = channel
        self.stale_after = stale_after

        self.bus = None
        self.connected = False
        self.connected_at = None
        self.last_seen = {}

        self.mappings = {}

        for name, settings in config["points"].items():
            can_config = settings["can"]

            arbitration_id = can_config["id"]

            self.mappings[arbitration_id] = {
                "name": name,
                "scale": can_config["scale"],
                "encoding": can_config["encoding"],
            }

    def connect(self):
        if self.connected:
            return

        self.bus = can.Bus(
            interface="socketcan",
            channel=self.channel,
        )

        self.connected = True
        self.connected_at = time.monotonic()
        self.last_seen.clear()

        logger.info("CAN adapter connected to %s", self.channel)

    def poll_once(self, timeout=1.0):
        if not self.connected or self.bus is None:
            raise ConnectionError("CAN adapter is not connected")

        try:
            message = self.bus.recv(timeout=timeout)

        except (can.CanError, OSError) as error:
            logger.error("CAN receive error: %s", error)
            self._handle_disconnect()
            return False

        if message is None:
            self._check_stale_points()
            return False

        if message.is_extended_id:
            logger.warning("Ignoring extended CAN frame")
            self._check_stale_points()
            return False

        if message.is_remote_frame or message.is_error_frame:
            logger.warning("Ignoring non-data CAN frame")
            self._check_stale_points()
            return False

        mapping = self.mappings.get(message.arbitration_id)

        if mapping is None:
            logger.debug(
                "Ignoring unknown CAN ID: 0x%03X",
                message.arbitration_id,
            )
            self._check_stale_points()
            return False

        point_name = mapping["name"]
        scale = mapping["scale"]
        encoding = mapping["encoding"]

        try:
            if encoding != "uint16_be":
                raise ValueError(
                    f"Unsupported CAN encoding: {encoding}"
                )

            if len(message.data) < 2:
                raise ValueError("CAN payload is shorter than 2 bytes")

            if (
                isinstance(scale, bool)
                or not isinstance(scale, (int, float))
                or not math.isfinite(scale)
                or scale <= 0
            ):
                raise ValueError(f"Invalid scale: {scale}")

            raw_value = int.from_bytes(
                message.data[0:2],
                byteorder="big",
                signed=False,
            )

            engineering_value = raw_value / scale

            self.table.update(
                point_name,
                engineering_value,
                source="can",
            )

            self.last_seen[point_name] = time.monotonic()

            logger.debug(
                "Updated %s = %s from CAN ID 0x%03X",
                point_name,
                engineering_value,
                message.arbitration_id,
            )

            self._check_stale_points()
            return True

        except (ValueError, TypeError, OverflowError) as error:
            logger.warning(
                "Invalid CAN data for %s: %s",
                point_name,
                error,
            )
            self.table.mark_stale(point_name)
            self._check_stale_points()
            return False
    def write_point(self, name, value):
        """Transmit a writable point as a CAN data frame."""

        if not self.connected or self.bus is None:
            raise ConnectionError("CAN adapter is not connected")

        point = self.table.get(name)

        if point is None:
            raise KeyError(f"Unknown point: {name}")

        if not point.writable:
            raise PermissionError(f"Point '{name}' is read-only")

        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError("Value must be a finite number")

        # Find the CAN mapping for this point.
        arbitration_id = None
        mapping = None

        for can_id, candidate in self.mappings.items():
            if candidate["name"] == name:
                arbitration_id = can_id
                mapping = candidate
                break

        if mapping is None:
            raise KeyError(f"No CAN mapping for point: {name}")

        if mapping["encoding"] != "uint16_be":
            raise ValueError("Unsupported CAN encoding")

        scale = mapping["scale"]

        if (
            isinstance(scale, bool)
            or not isinstance(scale, (int, float))
            or not math.isfinite(scale)
            or scale <= 0
        ):
            raise ValueError(f"Invalid CAN scale: {scale}")

        scaled_value = value * scale
        raw_value = round(scaled_value)

        # Reject values that cannot be represented exactly.
        if not math.isclose(
            scaled_value,
            raw_value,
            rel_tol=0,
            abs_tol=1e-9,
        ):
            raise ValueError(
                "Value cannot be represented with the configured scale"
            )

        if not 0 <= raw_value <= 65535:
            raise ValueError("Value exceeds the uint16 range")

        # First two bytes contain the scaled value.
        # Remaining six bytes are reserved and set to zero.
        payload = raw_value.to_bytes(2, byteorder="big") + bytes(6)

        message = can.Message(
            arbitration_id=arbitration_id,
            data=payload,
            is_extended_id=False,
        )

        try:
            self.bus.send(message, timeout=1.0)

        except (can.CanError, OSError) as error:
            logger.error("CAN transmission failed: %s", error)
            self._handle_disconnect()
            raise ConnectionError("CAN transmission failed") from error

        logger.info(
            "Transmitted CAN command: %s = %s, ID=0x%03X, raw=%d",
            name,
            value,
            arbitration_id,
            raw_value,
        )

        # Do not update the point table here.
        # Transmission is not confirmation that the device applied it.
        return True

    def _check_stale_points(self):
        now = time.monotonic()

        for mapping in self.mappings.values():
            name = mapping["name"]

            reference_time = self.last_seen.get(
                name,
                self.connected_at,
            )

            if (
                reference_time is not None
                and now - reference_time > self.stale_after
            ):
                self.table.mark_stale(name)

    def _handle_disconnect(self):
        for mapping in self.mappings.values():
            self.table.mark_stale(mapping["name"])

        self.close()

    def close(self):
        if self.bus is not None:
            self.bus.shutdown()
            self.bus = None

        self.connected = False
        self.connected_at = None

        logger.info("CAN adapter disconnected")

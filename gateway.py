
import time
import logging
import threading

from point_table import create_default_table
from config_validator import load_and_validate_config

from adapters.modbus_adapter import ModbusAdapter
from adapters.can_adapter import CANAdapter
from adapters.bacnet_adapter import BACnetAdapter


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

logger = logging.getLogger("gateway")


class Gateway:
    def __init__(self):
        logger.info("Loading gateway configuration")

        self.config = load_and_validate_config()
        self.table = create_default_table(self.config)

        # All adapters share the same point table.
        self.modbus = ModbusAdapter(self.table, self.config)
        self.can = CANAdapter(self.table, self.config)
        self.bacnet = BACnetAdapter(self.table, self.config)

        self.adapters = {
            "Modbus": self.modbus,
            "CAN": self.can,
            "BACnet": self.bacnet,
        }

        self.stop_event = threading.Event()
        self.threads = []

    def adapter_worker(self, name, adapter):
        logger.info("%s worker started", name)

        while not self.stop_event.is_set():

            # Connect or reconnect.
            if not adapter.connected:
                try:
                    adapter.connect()

                except Exception as error:
                    logger.warning(
                        "%s unavailable: %s. Retrying in 2 seconds",
                        name,
                        error,
                    )

                    self.stop_event.wait(2)
                    continue

            # Poll each protocol independently.
            try:
                if name == "CAN":
                    adapter.poll_once(timeout=1.0)
                else:
                    adapter.poll_once()

            except Exception:
                logger.exception("%s polling error", name)
                self.stop_event.wait(1)

        logger.info("%s worker stopped", name)

    def start(self):
        logger.info("Starting industrial gateway")

        try:
            for name, adapter in self.adapters.items():
                thread = threading.Thread(
                    target=self.adapter_worker,
                    args=(name, adapter),
                    name=f"{name}-worker",
                    daemon=True,
                )

                self.threads.append(thread)
                thread.start()

            # Monitor the shared point table.
            while not self.stop_event.is_set():
                logger.info(
                    "Point table: %s",
                    self.table.snapshot(),
                )

                self.stop_event.wait(2)

        except KeyboardInterrupt:
            logger.info("Shutdown requested")

        finally:
            self.stop()

    def stop(self):
        logger.info("Stopping gateway")

        self.stop_event.set()

        # Allow workers to finish their current operation.
        for thread in self.threads:
            thread.join(timeout=5)

        # Close all protocol connections.
        for name, adapter in self.adapters.items():
            try:
                adapter.close()
                logger.info("%s adapter closed", name)

            except Exception:
                logger.exception("Error closing %s adapter", name)

        logger.info("Gateway stopped")


if __name__ == "__main__":
    gateway = Gateway()
    gateway.start()

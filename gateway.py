
import argparse
import logging
import threading

from config_validator import load_and_validate_config
from adapters.modbus_adapter import ModbusAdapter
from adapters.can_adapter import CANAdapter
from adapters.bacnet_adapter import BACnetAdapter
from route_engine import RouteEngine


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

logger = logging.getLogger("gateway")


class Gateway:
    """Main application entry point for the industrial gateway."""

    def __init__(self, config_path="config/gateway.yaml"):
        logger.info("Loading gateway configuration: %s", config_path)

        self.config = load_and_validate_config(config_path)

        logger.info("Initializing protocol adapters")

        self.adapters = {
            "modbus_rtu": ModbusAdapter(self.config),
            "can": CANAdapter(self.config),
            "bacnet_ip": BACnetAdapter(self.config),
        }

        self.engine = RouteEngine(
            config=self.config,
            adapters=self.adapters,
        )

        self.stop_event = threading.Event()

    def start(self):
        """Start the route engine and keep the gateway running."""

        logger.info("Starting industrial gateway")

        try:
            started = self.engine.start()

            if not started:
                logger.error("No route workers started")
                return

            logger.info("Industrial gateway is running")

            while not self.stop_event.is_set():
                self.stop_event.wait(2)

        except KeyboardInterrupt:
            logger.info("Shutdown requested")

        except Exception:
            logger.exception("Gateway startup or runtime failure")
            raise

        finally:
            self.stop()

    def stop(self):
        """Stop the route engine and its protocol adapters."""

        logger.info("Stopping industrial gateway")

        self.stop_event.set()
        self.engine.stop()

        logger.info("Industrial gateway stopped")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Industrial Gateway"
    )

    parser.add_argument(
        "--config",
        default="config/gateway.yaml",
        help="Path to gateway configuration YAML",
    )

    args = parser.parse_args()

    gateway = Gateway(config_path=args.config)
    gateway.start()

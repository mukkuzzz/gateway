import argparse
import logging
import signal
import sys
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

    def request_shutdown(self, signum, frame):
        """Request graceful shutdown after an OS signal."""
        logger.info("Shutdown signal received: %s", signum)
        self.stop_event.set()

    def start(self):
        """Start the route engine and keep the gateway running."""

        logger.info("Starting industrial gateway")

        try:
            started = self.engine.start()

            if not started:
                logger.error("No route workers started")
                return False

            logger.info("Industrial gateway is running")

            while not self.stop_event.is_set():
                self.stop_event.wait(2)

            return True

        except KeyboardInterrupt:
            logger.info("Shutdown requested")
            return True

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


def main():
    parser = argparse.ArgumentParser(
        description="Industrial Gateway"
    )

    parser.add_argument(
        "--config",
        default="config/gateway.yaml",
        help="Path to gateway configuration YAML",
    )

    args = parser.parse_args()

    try:
        gateway = Gateway(config_path=args.config)

        signal.signal(signal.SIGTERM, gateway.request_shutdown)

        started = gateway.start()
        return 0 if started else 1

    except Exception:
        logger.exception("Gateway failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())

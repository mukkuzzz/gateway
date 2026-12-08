"""Command-line entry point for the Gateway HMI service."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading

from .api import HmiServer
from .runtime import GatewayRuntime

logger = logging.getLogger("hmi.server")

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Serve Gateway snapshots over a local HTTP/JSON API and own one "
            "real Gateway runtime."
        )
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="bind address (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="TCP port (default: 8765)",
    )
    parser.add_argument(
        "--mode",
        choices=("demo", "live"),
        default="demo",
        help="demo uses controlled simulators; live uses the real config",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="gateway config path for live mode",
    )
    parser.add_argument(
        "--can-transport",
        choices=("auto", "socketcan", "virtual"),
        default="auto",
        help="demo CAN transport (default: auto)",
    )
    parser.add_argument(
        "--can-interface",
        default="vcan0",
        help="SocketCAN interface for demo mode (default: vcan0)",
    )
    parser.add_argument(
        "--autostart",
        action="store_true",
        help="start the Gateway as soon as the service is ready",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
    )
    return parser.parse_args(argv)


def _install_signal_handlers(stop_event):
    def request_stop(signum, frame):
        logger.info("Shutdown signal received: %s", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)


def _print_capabilities(runtime, host, port):
    snapshot = runtime.snapshot(0)
    transport = snapshot.get("transport", {})

    print(f"Gateway HMI service listening on http://{host}:{port}")
    print(f"Mode: {runtime.mode}")

    for key in ("modbus", "bacnet", "can"):
        label = transport.get(key, {}).get("label")
        if label:
            print(f"  {key:7s} {label}")

    print(
        "The service owns exactly one Gateway runtime; do not run a second "
        "gateway.py against the same buses."
    )
    sys.stdout.flush()


def main(argv=None):
    args = parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format=LOG_FORMAT,
    )

    try:
        runtime = GatewayRuntime(
            mode=args.mode,
            config_path=args.config,
            can_transport=args.can_transport,
            can_interface=args.can_interface,
        )
    except Exception:
        logger.exception("Could not initialize the Gateway runtime")
        return 2

    if args.autostart:
        try:
            runtime.start()
        except Exception:
            # Keep serving so the HMI can display the real error and the
            # operator can retry.  The runtime state is "error".
            logger.exception("Autostart failed; service remains available")

    try:
        server = HmiServer((args.host, args.port), runtime)
    except OSError:
        logger.exception(
            "Could not bind %s:%s (is another HMI service running?)",
            args.host,
            args.port,
        )
        runtime.close()
        return 2

    host, port = server.server_address[:2]

    thread = threading.Thread(
        target=server.serve_forever,
        name="hmi-http",
        daemon=True,
    )
    thread.start()

    stop_event = threading.Event()
    _install_signal_handlers(stop_event)

    exit_code = 0

    try:
        _print_capabilities(runtime, host, port)
        while not stop_event.wait(0.5):
            if not thread.is_alive():
                logger.error("HTTP server thread exited unexpectedly")
                exit_code = 1
                break
    finally:
        logger.info("Stopping Gateway HMI service")
        server.shutdown()
        server.server_close()
        runtime.close()

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

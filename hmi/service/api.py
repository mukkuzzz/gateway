"""Local HTTP/JSON API for the Gateway HMI.

The API is intentionally small and bound to loopback by default.  It exposes
snapshots produced from the real Gateway runtime plus three commands:

* start the Gateway runtime,
* stop the Gateway runtime,
* write a value to a configured writable endpoint through its real protocol
  transport.
"""

from __future__ import annotations

import json
import logging
import math
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .runtime import RuntimeConflict, RuntimeNotRunning

logger = logging.getLogger(__name__)

API_VERSION = 1
MAX_BODY_BYTES = 64 * 1024
MAX_EVENTS = 200


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _integer(value, *, name, minimum, maximum, default):
    if value is None or value == "":
        return default

    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ApiError(400, f"{name} must be an integer") from exc

    if number < minimum or number > maximum:
        raise ApiError(
            400,
            f"{name} must be between {minimum} and {maximum}",
        )

    return number


class HmiRequestHandler(BaseHTTPRequestHandler):
    server_version = "GatewayHMI/1"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------------
    # Plumbing
    # ------------------------------------------------------------------

    @property
    def runtime(self):
        return self.server.runtime

    def log_message(self, fmt, *args):
        logger.debug("%s - %s", self.address_string(), fmt % args)

    def _send_json(self, status, payload):
        body = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message, **extra):
        payload = {
            "error": message,
            "status": status,
            "api_version": API_VERSION,
        }
        payload.update(extra)
        self._send_json(status, payload)

    def _read_json(self):
        raw_length = self.headers.get("Content-Length")

        if raw_length is None:
            return {}

        try:
            length = int(raw_length)
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "Invalid Content-Length") from exc

        if length < 0 or length > MAX_BODY_BYTES:
            raise ApiError(413, "Request body is too large")

        if length == 0:
            return {}

        body = self.rfile.read(length)

        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "Request body must be valid JSON") from exc

        if not isinstance(payload, dict):
            raise ApiError(400, "Request body must be a JSON object")

        return payload

    # ------------------------------------------------------------------
    # Routing
    # ------------------------------------------------------------------

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        try:
            if path == "/":
                self._send_json(
                    200,
                    {
                        "service": "gateway-hmi",
                        "api_version": API_VERSION,
                        "endpoints": [
                            "GET /api/health",
                            "GET /api/snapshot?events=60",
                            "GET /api/routes",
                            "POST /api/runtime/start",
                            "POST /api/runtime/stop",
                            "POST /api/source",
                        ],
                    },
                )
                return

            if path == "/api/health":
                config_meta = self.runtime.store.config_meta
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "service": "gateway-hmi",
                        "api_version": API_VERSION,
                        "mode": self.runtime.mode,
                        "config": {
                            "name": config_meta.get("name"),
                            "path": config_meta.get("path"),
                        },
                    },
                )
                return

            if path == "/api/snapshot":
                query = parse_qs(parsed.query)
                events = _integer(
                    query.get("events", [None])[0],
                    name="events",
                    minimum=0,
                    maximum=MAX_EVENTS,
                    default=60,
                )
                self._send_json(200, self.runtime.snapshot(events))
                return

            if path == "/api/routes":
                self._send_json(
                    200,
                    {
                        "routes": self.runtime.store.route_definitions(),
                    },
                )
                return

            self._error(404, f"Unknown endpoint: {path}")

        except ApiError as exc:
            self._error(exc.status, exc.message)
        except Exception:
            logger.exception("Unhandled GET failure: %s", self.path)
            self._error(500, "Internal service error")

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        try:
            if path == "/api/runtime/start":
                snapshot = self.runtime.start()
                self._send_json(200, {"ok": True, "snapshot": snapshot})
                return

            if path == "/api/runtime/stop":
                snapshot = self.runtime.stop()
                self._send_json(200, {"ok": True, "snapshot": snapshot})
                return

            if path == "/api/source":
                payload = self._read_json()
                result = self._apply_source(payload)
                self._send_json(200, {"ok": True, **result})
                return

            self._error(404, f"Unknown endpoint: {path}")

        except ApiError as exc:
            self._error(exc.status, exc.message)
        except RuntimeConflict as exc:
            self._error(409, str(exc), snapshot=self.runtime.snapshot())
        except RuntimeNotRunning as exc:
            self._error(503, str(exc))
        except RuntimeError as exc:
            self._error(500, str(exc))
        except KeyError as exc:
            self._error(404, f"Unknown route: {exc.args[0]}")
        except ValueError as exc:
            self._error(400, str(exc))
        except Exception:
            logger.exception("Unhandled POST failure: %s", self.path)
            self._error(500, "Internal service error")

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    def _apply_source(self, payload):
        route_id = payload.get("route_id")
        route_name = payload.get("route")
        side = payload.get("side", "source")
        value = payload.get("value")

        if route_id is None and route_name is not None:
            match = next(
                (
                    definition["id"]
                    for definition in self.runtime.store.definitions
                    if definition["name"] == route_name
                ),
                None,
            )
            if match is None:
                raise ApiError(
                    404,
                    f"Unknown route name: {route_name}",
                )
            route_id = match

        if not isinstance(route_id, str) or not route_id:
            raise ApiError(400, "route_id is required")

        if side not in ("source", "destination"):
            raise ApiError(400, "side must be source or destination")

        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ApiError(400, "value must be a finite number")

        return self.runtime.source(route_id, side, value)


class HmiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, runtime):
        super().__init__(address, HmiRequestHandler)
        self.runtime = runtime

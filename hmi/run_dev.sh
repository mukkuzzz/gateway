#!/usr/bin/env bash
#
# One-command development-PC demonstration:
#   * starts the local HMI service (which owns one real Gateway runtime),
#   * waits until the API is answering and the demo gateway is running,
#   * builds the Qt Widgets app when needed,
#   * runs the Qt app against the service.
#
# Extra arguments are passed to the Qt app, for example:
#   ./hmi/run_dev.sh --fullscreen
#   ./hmi/run_dev.sh --page route --route r5_bidirectional_modbus_can
#
# Environment overrides:
#   PYTHON, HMI_PORT, HMI_HOST, CAN_TRANSPORT, CAN_INTERFACE,
#   QT_SCALE_FACTOR, HMI_BUILD_DIR, HMI_LOG_DIR
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -z "${PYTHON:-}" ]; then
    if [ -x "$ROOT/.venv/bin/python" ]; then
        PYTHON="$ROOT/.venv/bin/python"
    else
        PYTHON="python3"
    fi
fi

HOST="${HMI_HOST:-127.0.0.1}"
PORT="${HMI_PORT:-8765}"
CAN_TRANSPORT="${CAN_TRANSPORT:-auto}"
CAN_INTERFACE="${CAN_INTERFACE:-vcan0}"
SCALE_FACTOR="${QT_SCALE_FACTOR:-2}"
BUILD_DIR="${HMI_BUILD_DIR:-$ROOT/hmi/build}"
BINARY="$BUILD_DIR/gateway-hmi"
LOG_DIR="${HMI_LOG_DIR:-$ROOT/logs}"
SERVICE_LOG="$LOG_DIR/hmi-service.log"
SERVICE_PID=""

mkdir -p "$LOG_DIR"

cleanup() {
    if [ -n "$SERVICE_PID" ] && kill -0 "$SERVICE_PID" 2>/dev/null; then
        echo "Stopping HMI service (pid $SERVICE_PID)..."
        kill "$SERVICE_PID" 2>/dev/null || true
        wait "$SERVICE_PID" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

needs_build() {
    [ ! -x "$BINARY" ] && return 0

    local newer
    newer="$(find "$ROOT/hmi/qt" -type f \
        \( -name '*.cpp' -o -name '*.h' -o -name 'CMakeLists.txt' \) \
        -newer "$BINARY" -print -quit 2>/dev/null || true)"
    [ -n "$newer" ]
}

if needs_build; then
    echo "Building Qt HMI in $BUILD_DIR ..."
    cmake -S "$ROOT/hmi/qt" -B "$BUILD_DIR" -G Ninja \
        -DCMAKE_BUILD_TYPE=Release
    cmake --build "$BUILD_DIR"
fi

if [ ! -x "$BINARY" ]; then
    echo "Qt HMI binary was not produced: $BINARY" >&2
    exit 1
fi

echo "Starting HMI service on http://$HOST:$PORT (CAN: $CAN_TRANSPORT/$CAN_INTERFACE)"
echo "Service log: $SERVICE_LOG"

"$PYTHON" -B -m hmi.service.server \
    --host "$HOST" \
    --port "$PORT" \
    --mode demo \
    --can-transport "$CAN_TRANSPORT" \
    --can-interface "$CAN_INTERFACE" \
    --autostart >"$SERVICE_LOG" 2>&1 &
SERVICE_PID=$!

if ! "$PYTHON" - "$HOST" "$PORT" <<'PY'
import json
import sys
import time
import urllib.error
import urllib.request

host, port = sys.argv[1], int(sys.argv[2])
url = f"http://{host}:{port}/api/snapshot?events=1"
deadline = time.monotonic() + 30.0
last_error = None

while time.monotonic() < deadline:
    try:
        with urllib.request.urlopen(url, timeout=1.0) as response:
            snapshot = json.load(response)

        state = snapshot.get("gateway", {}).get("state")
        if state == "running":
            print(
                "Demo gateway running: "
                f"{len(snapshot.get('routes', []))} routes, "
                f"mode={snapshot.get('service', {}).get('mode')}"
            )
            raise SystemExit(0)

        last_error = f"gateway state is {state!r}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        last_error = str(exc)

    time.sleep(0.25)

print(f"HMI service did not become ready: {last_error}", file=sys.stderr)
raise SystemExit(1)
PY
then
    echo "--- service log ---" >&2
    tail -n 40 "$SERVICE_LOG" >&2 || true
    exit 1
fi

if ! kill -0 "$SERVICE_PID" 2>/dev/null; then
    echo "HMI service process exited unexpectedly." >&2
    echo "--- service log ---" >&2
    tail -n 40 "$SERVICE_LOG" >&2 || true
    exit 1
fi

echo "Launching Qt HMI (QT_SCALE_FACTOR=$SCALE_FACTOR)"
QT_SCALE_FACTOR="$SCALE_FACTOR" "$BINARY" \
    --api "http://$HOST:$PORT" \
    "$@"

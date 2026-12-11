#!/usr/bin/env bash
#
# One-command Gateway HMI entry point.
#
#   cd hmi && ./app.sh
#
# The script:
#   1. resolves the project root and the authoritative config path,
#   2. validates that config before anything is started,
#   3. refuses to start a second Gateway runtime or to reuse an unrelated
#      process listening on the HMI port,
#   4. starts the live-only HMI service (which owns exactly one real Gateway
#      runtime) unless a Gateway HMI service is already running,
#   5. waits for the local HTTP API,
#   6. builds the Qt app on a development PC when needed (never on the board),
#   7. launches the native Qt Widgets HMI and shuts the service down cleanly.
#
# Optional environment overrides:
#   GATEWAY_CONFIG      explicit config path (default: <root>/config/gateway.yaml)
#   PYTHON              Python interpreter with the Gateway requirements
#   HMI_HOST            API bind/connect address (default: 127.0.0.1)
#   HMI_PORT            API port (default: 8765)
#   HMI_BUILD_DIR       Qt build directory (default: <root>/hmi/build)
#   HMI_LOG_DIR         log directory (default: <root>/logs)
#   HMI_SKIP_BUILD=1    never build; require the existing binary
#   HMI_CMAKE_ARGS      extra arguments for the CMake configure step
#   QT_QPA_PLATFORM     Qt platform plugin (auto-selected on ARM)
#   HMI_TOUCH_DEVICE    evdev touch device, e.g. /dev/input/event0
#
# Any extra arguments are passed to the Qt HMI, for example:
#   ./app.sh --fullscreen
#   ./app.sh --page route --route motor_speed
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"

CONFIG="${GATEWAY_CONFIG:-$ROOT/config/gateway.yaml}"
HOST="${HMI_HOST:-127.0.0.1}"
PORT="${HMI_PORT:-8765}"
BUILD_DIR="${HMI_BUILD_DIR:-$ROOT/hmi/build}"
BINARY="$BUILD_DIR/gateway-hmi"
LOG_DIR="${HMI_LOG_DIR:-$ROOT/logs}"
SERVICE_LOG="$LOG_DIR/hmi-service.log"
SERVICE_PID=""
SERVICE_OWNED=0

mkdir -p "$LOG_DIR"

if [ -z "${PYTHON:-}" ]; then
    if [ -x "$ROOT/.venv/bin/python" ]; then
        PYTHON="$ROOT/.venv/bin/python"
    else
        PYTHON="python3"
    fi
fi

log() { printf '%s\n' "$*"; }
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

cleanup() {
    if [ "$SERVICE_OWNED" = "1" ] && [ -n "$SERVICE_PID" ] \
        && kill -0 "$SERVICE_PID" 2>/dev/null; then
        log "Stopping HMI service (pid $SERVICE_PID)..."
        kill -TERM "$SERVICE_PID" 2>/dev/null || true
        wait "$SERVICE_PID" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# ---------------------------------------------------------------------------
# 1. Configuration: explicit, authoritative, validated up front.
# ---------------------------------------------------------------------------

[ -f "$CONFIG" ] || fail "Gateway configuration not found: $CONFIG"
CONFIG="$(cd "$(dirname "$CONFIG")" && pwd)/$(basename "$CONFIG")"

log "Config: $CONFIG"

if ! "$PYTHON" -B - "$CONFIG" <<'PY'
import sys

from config_validator import load_and_validate_config

path = sys.argv[1]

try:
    load_and_validate_config(path)
except Exception as exc:  # noqa: BLE001 - report the real validation error
    print(f"Configuration validation failed: {type(exc).__name__}: {exc}",
          file=sys.stderr)
    raise SystemExit(1)

print("Configuration validated.")
PY
then
    fail "Refusing to start with an invalid configuration."
fi

# ---------------------------------------------------------------------------
# 2. Detect an existing HMI service or a conflicting Gateway process.
# ---------------------------------------------------------------------------

probe_health() {
    "$PYTHON" -B - "$HOST" "$PORT" <<'PY'
import json
import sys
import urllib.error
import urllib.request

host, port = sys.argv[1], int(sys.argv[2])
url = f"http://{host}:{port}/api/health"

try:
    with urllib.request.urlopen(url, timeout=2.0) as response:
        payload = json.load(response)
except (urllib.error.URLError, OSError, ValueError):
    raise SystemExit(1)

if payload.get("service") != "gateway-hmi":
    raise SystemExit(1)

print(payload.get("config", {}).get("path", ""))
PY
}

port_in_use() {
    "$PYTHON" -B - "$HOST" "$PORT" <<'PY'
import socket
import sys

host, port = sys.argv[1], int(sys.argv[2])

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    sock.settimeout(0.5)
    raise SystemExit(0 if sock.connect_ex((host, port)) == 0 else 1)
PY
}

ATTACH=0
EXISTING_CONFIG="$(probe_health 2>/dev/null || true)"

if [ -n "$EXISTING_CONFIG" ]; then
    if [ "$EXISTING_CONFIG" != "$CONFIG" ]; then
        fail "A Gateway HMI service is already running with a different config:
  running: $EXISTING_CONFIG
  requested: $CONFIG
Stop that service before starting another one."
    fi
    log "Found a running Gateway HMI service on http://$HOST:$PORT; attaching."
    ATTACH=1
elif port_in_use; then
    fail "Port $HOST:$PORT is in use by another process (not a Gateway HMI service)."
fi

if [ "$ATTACH" = "0" ]; then
    if command -v pgrep >/dev/null 2>&1; then
        # A standalone gateway.py would own the same physical buses.  Do not
        # start a second runtime against them.
        CONFLICTS="$(pgrep -af 'python[^ ]* .*gateway\.py' 2>/dev/null || true)"
        if [ -n "$CONFLICTS" ]; then
            printf '%s\n' "$CONFLICTS" >&2
            fail "A gateway.py process is already running; stop it before starting the HMI."
        fi
    fi
fi

# ---------------------------------------------------------------------------
# 3. Build the Qt app on a development PC (never on the target board).
# ---------------------------------------------------------------------------

MACHINE="$(uname -m)"
IS_ARM=0
case "$MACHINE" in
    armv7l|armv6l|aarch64) IS_ARM=1 ;;
esac

needs_build() {
    [ ! -x "$BINARY" ] && return 0

    local newer
    newer="$(find "$ROOT/hmi/qt" -type f \
        \( -name '*.cpp' -o -name '*.h' -o -name 'CMakeLists.txt' \) \
        -newer "$BINARY" -print -quit 2>/dev/null || true)"
    [ -n "$newer" ]
}

if [ "${HMI_SKIP_BUILD:-0}" = "1" ]; then
    [ -x "$BINARY" ] || fail "HMI_SKIP_BUILD=1 but no binary exists at $BINARY"
elif [ "$IS_ARM" = "1" ]; then
    [ -x "$BINARY" ] || fail \
        "No ARM HMI binary at $BINARY. Cross-compile it on the development PC (see hmi/README.md); this script never compiles on the board."
else
    if needs_build; then
        command -v cmake >/dev/null 2>&1 || fail "cmake is required to build the Qt HMI."
        log "Building Qt HMI in $BUILD_DIR ..."
        # shellcheck disable=SC2086
        cmake -S "$ROOT/hmi/qt" -B "$BUILD_DIR" -G Ninja \
            -DCMAKE_BUILD_TYPE=Release ${HMI_CMAKE_ARGS:-}
        cmake --build "$BUILD_DIR"
    fi
    [ -x "$BINARY" ] || fail "Qt HMI binary was not produced: $BINARY"
fi

# ---------------------------------------------------------------------------
# 4. Start the live HMI service unless one is already running.
# ---------------------------------------------------------------------------

if [ "$ATTACH" = "0" ]; then
    log "Starting HMI service on http://$HOST:$PORT (log: $SERVICE_LOG)"
    "$PYTHON" -B -m hmi.service.server \
        --host "$HOST" \
        --port "$PORT" \
        --config "$CONFIG" \
        --autostart >"$SERVICE_LOG" 2>&1 &
    SERVICE_PID=$!
    SERVICE_OWNED=1
fi

# ---------------------------------------------------------------------------
# 5. Wait for the API.  A Gateway start error is shown by the HMI, not hidden.
# ---------------------------------------------------------------------------

if ! "$PYTHON" -B - "$HOST" "$PORT" <<'PY'
import json
import sys
import time
import urllib.error
import urllib.request

host, port = sys.argv[1], int(sys.argv[2])
url = f"http://{host}:{port}/api/health"
deadline = time.monotonic() + 30.0
last_error = None

while time.monotonic() < deadline:
    try:
        with urllib.request.urlopen(url, timeout=1.0) as response:
            payload = json.load(response)
        if payload.get("service") == "gateway-hmi":
            raise SystemExit(0)
        last_error = f"unexpected service {payload.get('service')!r}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        last_error = str(exc)

    time.sleep(0.25)

print(f"HMI service did not become ready: {last_error}", file=sys.stderr)
raise SystemExit(1)
PY
then
    if [ "$SERVICE_OWNED" = "1" ] && ! kill -0 "$SERVICE_PID" 2>/dev/null; then
        printf '%s\n' "--- service log ---" >&2
        tail -n 40 "$SERVICE_LOG" >&2 || true
    fi
    fail "HMI service did not become ready."
fi

if [ "$SERVICE_OWNED" = "1" ] && ! kill -0 "$SERVICE_PID" 2>/dev/null; then
    printf '%s\n' "--- service log ---" >&2
    tail -n 40 "$SERVICE_LOG" >&2 || true
    fail "HMI service process exited unexpectedly."
fi

# ---------------------------------------------------------------------------
# 6. Display environment and launch the native Qt HMI.
# ---------------------------------------------------------------------------

if [ -z "${QT_QPA_PLATFORM:-}" ]; then
    if [ -n "${WAYLAND_DISPLAY:-}" ]; then
        export QT_QPA_PLATFORM="wayland"
    elif [ "$IS_ARM" = "1" ] && [ -e /dev/fb0 ]; then
        export QT_QPA_PLATFORM="linuxfb:fb=/dev/fb0"
    elif [ -z "${DISPLAY:-}" ] && [ -e /dev/fb0 ]; then
        export QT_QPA_PLATFORM="linuxfb:fb=/dev/fb0"
    fi
fi

if [ -n "${HMI_TOUCH_DEVICE:-}" ]; then
    export QT_QPA_GENERIC_PLUGINS="evdevtouch:${HMI_TOUCH_DEVICE}"
fi

log "Launching Qt HMI (platform: ${QT_QPA_PLATFORM:-default})"
"$BINARY" --api "http://$HOST:$PORT" "$@"

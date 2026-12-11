# Gateway HMI

A native Qt 6 Widgets touch HMI for the Gateway PoC. The Qt app is a thin
HTTP/JSON client; all routing, conversion, protocol handling and verification
semantics stay in the existing Python Gateway runtime.

```
Qt 6 Widgets app (C++17)
        │  HTTP/JSON on 127.0.0.1:8765, ~2 Hz snapshots
        ▼
HMI service (Python, stdlib http.server)
        │  owns exactly one real Gateway instance
        ▼
Production Gateway / RouteEngine / adapters
        │
        ├── Modbus RTU  (config/gateway.yaml)
        ├── CAN         (config/gateway.yaml, real SocketCAN)
        └── BACnet/IP   (config/gateway.yaml)
```

The HMI cannot start a second Gateway while the service owns one, and the
service does not reimplement routing, conversion, encoding or decoding.

## Single authoritative configuration

`config/gateway.yaml` is the **only** configuration used by the Gateway and by
this HMI. `hmi/app.sh` passes that path explicitly to the HMI service, and the
service passes the same path to the production `Gateway` class. There is no
configuration discovery, no fallback file and no generated configuration.

The active config filename is shown in the navigation bar of the HMI
(`cfg: gateway.yaml`) and exposed by the API as `snapshot.config`.

See [`config/README.md`](../config/README.md) for the status of the other YAML
files. They are **DEPRECATED** for production and are never loaded by this HMI.

## No simulation

The HMI service is live-only. It has:

* no demo mode,
* no controlled Modbus/BACnet simulators,
* no CAN peer simulator,
* no `vcan0` or `python-can` virtual transport,
* no fabricated values, events or readback results.

`hmi/service/runtime.py` rejects a configuration whose CAN interface starts
with `vcan`. If a configured device is missing, the UI shows the real
connection state and error; it never marks a route successful or verified.

## What the HMI displays

* **Gateway overview**: state (stopped/starting/running/stopping/error), active
  config filename, worker count, real error/warning, Modbus/CAN/BACnet
  connection state, and start/stop controls.
* **Routes** from the active config: route id, source and destination protocol
  and point, direction, last observed source value, and forwarding state.
* **Route detail**: source value with timestamp and origin (engine observation
  or readback), datatype/scale/offset, last attempt, last write result, last
  error, and any available readback.
* **Recent events**: only records emitted by the real RouteEngine and adapters.

The UI distinguishes:

| State | Meaning |
| --- | --- |
| `OBSERVED` | A source value was read; nothing was forwarded. |
| `UNVERIFIED` | The engine reported a forward, but no independent readback confirms it. |
| `PENDING` | A forward happened; the readback is older than the forward. |
| `VERIFIED` | An independent destination readback matches the forwarded value. |
| `MISMATCH` | The readback differs from the forwarded value. |
| `FAILED` | The latest write failed. |

Live readbacks performed by the production adapters are marked
`not independent`, so a live route normally shows `UNVERIFIED` with
`Readback unavailable`/verification-unavailable text. Only an independent
observer can produce `VERIFIED`. The HMI never upgrades a production read to a
verification.

## Development-PC build

Requirements:

* Linux x86_64 with Python 3 and the project `requirements.txt`
* Qt 6 Widgets + Network development packages (`qt6-base-dev` on Debian/Ubuntu)
* CMake, Ninja, a C++17 compiler

The HMI is built from source by `app.sh` when the binary is missing or older
than the Qt sources:

```bash
cd hmi
./app.sh
```

`app.sh` resolves the project root, validates `config/gateway.yaml`, refuses to
start a second Gateway, starts the HMI service, waits for the API, launches the
Qt app and stops the service it started when the app exits.

Useful overrides:

```bash
GATEWAY_CONFIG=/abs/path/config/gateway.yaml ./app.sh
HMI_PORT=8766 ./app.sh
HMI_SKIP_BUILD=1 ./app.sh
./app.sh --fullscreen
./app.sh --page route --route motor_speed
```

Manual build only (development PC):

```bash
cmake -S hmi/qt -B hmi/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build hmi/build
QT_QPA_PLATFORM=offscreen hmi/build/gateway-hmi --help
```

## ARMv7 cross-compile (STM32MP135F-DK)

The board must run a prebuilt ARMv7 binary. **Never compile on the board.**
This repository was inspected on a development PC with no ARM toolchain, no
OpenSTLinux SDK and no ARM Qt 6 sysroot, so no ARM binary was produced or
verified here. The procedure below is therefore **UNVERIFIED** until it is run
with a real SDK.

Use the OpenSTLinux SDK matching the board image (the SDK provides
`environment-setup-*` with an ARMv7 toolchain and a Qt 6 sysroot):

```bash
# 1. On the development PC: enter the cross SDK environment.
source /opt/st/stm32mp1-<version>/environment-setup-<target>

# 2. Confirm the cross Qt and compiler are active.
echo "$CC"
echo "$CXX"
qmake6 -query QT_VERSION QT_INSTALL_PREFIX QT_INSTALL_PLUGINS

# 3. Configure and build in a separate build tree.
cmake -S hmi/qt -B hmi/build-arm \
    -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_TOOLCHAIN_FILE="$OECORE_NATIVE_SYSROOT/usr/share/cmake/OEToolchainConfig.cmake"

cmake --build hmi/build-arm

# 4. Verify the architecture and dynamic dependencies.
file hmi/build-arm/gateway-hmi          # must be ARM 32-bit
arm-<vendor>-linux-gnueabi-readelf -d hmi/build-arm/gateway-hmi | grep NEEDED
```

If the SDK does not ship `OEToolchainConfig.cmake`, point CMake at the cross
`qt6-config`/`Qt6Config.cmake` via `CMAKE_PREFIX_PATH` and supply a toolchain
file that sets `CMAKE_SYSTEM_NAME=Linux`, `CMAKE_SYSTEM_PROCESSOR=arm`, the
cross `CMAKE_C_COMPILER`/`CMAKE_CXX_COMPILER`, and `CMAKE_SYSROOT`.

The runtime package needs at least:

* `libQt6Core.so.6`, `libQt6Gui.so.6`, `libQt6Widgets.so.6`, `libQt6Network.so.6`
* Qt platform plugin `libqlinuxfb.so`
* Qt generic input plugin `libqevdevtouchplugin.so` (or the board's tslib
  touch plugin)
* a font usable by Qt (the app requests `DejaVu Sans`; if absent Qt falls back)

Copy the binary and required libraries/plugins into a deployment directory,
for example `/opt/gateway/`, keeping the Qt plugin directory layout:

```bash
scp hmi/build-arm/gateway-hmi root@<board>:/opt/gateway/hmi/
```

Check dependencies on the board without installing anything:

```bash
ldd /opt/gateway/hmi/gateway-hmi | grep 'not found'
```

## Board launch

The exact one-command entry point on the board, assuming the project (or the
deployed subset) is at `/opt/gateway`:

```bash
cd /opt/gateway/hmi && ./app.sh
```

`app.sh` detects `armv7l`/`aarch64`, refuses to compile on the board, requires
an existing binary, selects `linuxfb` when `/dev/fb0` exists, and passes the
explicit config path.

Framebuffer environment used by `app.sh` on the board:

```bash
export QT_QPA_PLATFORM="linuxfb:fb=/dev/fb0"
export QT_QPA_GENERIC_PLUGINS="evdevtouch:/dev/input/event0"
```

Set these explicitly if needed:

```bash
QT_QPA_PLATFORM="linuxfb:fb=/dev/fb0" \
HMI_TOUCH_DEVICE=/dev/input/event0 \
./app.sh
```

If the board runs Weston and you prefer Wayland, set
`QT_QPA_PLATFORM=wayland` instead. Do not run the HMI on the framebuffer and on
Weston at the same time.

### Touchscreen verification procedure (UNVERIFIED here)

Run these on the board and record the output:

1. **Display and framebuffer**
   ```bash
   cat /sys/class/graphics/fb0/virtual_size
   cat /sys/class/graphics/fb0/bits_per_pixel
   ls -l /dev/fb0
   ```
   Expect 480×272 and a usable framebuffer.
2. **Touch device**
   ```bash
   ls -l /dev/input/event*
   cat /proc/bus/input/devices
   ```
   Identify the touch controller's `eventN`.
3. **Qt runtime**
   ```bash
   qmake6 -query QT_VERSION
   find /usr/lib -name 'libqlinuxfb.so'
   find /usr/lib -name '*evdevtouch*' -o -name '*tslib*'
   ```
4. **Launch and interact**
   ```bash
   cd /opt/gateway/hmi && HMI_TOUCH_DEVICE=/dev/input/event0 ./app.sh
   ```
   Confirm taps select routes, the back/Events controls work, the start/stop
   buttons respond, and the displayed config filename is `gateway.yaml`.
5. **Event device sanity**
   ```bash
   evtest /dev/input/event0
   ```
   (Only if `evtest` is already installed; do not install packages.)

## Hardware probe scripts

Read-only diagnostics are provided. They install nothing and change no
configuration:

```bash
./hmi/board_probe.sh      | tee /tmp/gateway-board-probe.txt
./hmi/protocol_probe.sh   | tee /tmp/gateway-protocol-probe.txt
```

`board_probe.sh` reports CPU/memory, framebuffer, Qt runtime/plugins, Python
packages and service state. `protocol_probe.sh` reports CAN interfaces,
Modbus serial ports and BACnet/IP UDP listeners.

### Probe status in this environment

The probe scripts have **not** been run on the target board from this
environment, and no board was reachable. Paste the two outputs above into this
section when the board is available. Until then, all physical-device and
touchscreen claims are **UNVERIFIED**.

## Testing

Software tests (run on the development PC):

```bash
.venv/bin/python -B -m unittest tests.test_hmi_service -v
```

They cover configuration loading, route metadata from `config/gateway.yaml`,
truthful snapshot/verification states, event parsing, transport descriptions,
the live-only runtime lifecycle and rejection of `vcan` configurations.

Qt build test:

```bash
cmake --build hmi/build
```

End-to-end smoke test without a display:

```bash
QT_QPA_PLATFORM=offscreen HMI_SKIP_BUILD=1 \
  ./hmi/app.sh --screenshot /tmp/gateway-hmi.png --screenshot-delay 1500
```

### Verified vs unverified

Verified in this environment:

* `config/gateway.yaml` validates and is passed explicitly end to end.
* The HMI service starts live-only, owns one Gateway runtime and refuses a
  `vcan` configuration.
* Snapshot/verification semantics never mark a source observation or a
  non-independent read as `VERIFIED`.
* Qt 6 Widgets app builds and launches offscreen; the API returns the active
  config filename.
* The Python unit tests above pass.

Unverified (requires the physical board and devices):

* ARMv7 cross-compile and the resulting binary.
* `linuxfb` rendering at 480×272 on the DK.
* Touch input via `evdevtouch`/`tslib`.
* Real Modbus RTU, CAN and BACnet/IP communication.
* End-to-end forwarding and independent destination verification.

A CAN interface that is `UP`/`ERROR-ACTIVE` at 500 kbit/s proves only the
interface state, never end-to-end communication with a peer.

## API

The service binds to loopback by default:

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Service health |
| GET | `/api/snapshot?events=60` | Full state, config metadata, routes, events |
| GET | `/api/routes` | Route definitions from the active config |
| POST | `/api/runtime/start` | Start the owned Gateway runtime |
| POST | `/api/runtime/stop` | Stop the owned Gateway runtime |
| POST | `/api/source` | Write a value through a configured real endpoint |

Do not run a standalone `gateway.py` against the same buses while the HMI
service owns the runtime. `app.sh` refuses to start when it detects one.

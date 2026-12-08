# Gateway HMI

A small touch HMI for the Gateway PoC, built as a native Qt 6 Widgets
application with a local Python service. The service owns the existing
production `Gateway`; the Qt app is only an HTTP/JSON client.

The intended target is the STM32MP135F-DK (480 × 272 capacitive touchscreen)
running OpenSTLinux with Weston. The same C++ UI is used on the development PC
and, when the toolchain is available, on the board.

## Architecture

```text
Qt 6 Widgets app (C++)
        │  HTTP/JSON on 127.0.0.1:8765, ~2 Hz snapshots
        ▼
HMI service (Python, stdlib http.server)
        │  owns exactly one Gateway instance
        ▼
Production Gateway / RouteEngine / protocol adapters
        │
        ├── Modbus RTU  (socat PTYs + controlled slave in demo)
        ├── CAN         (SocketCAN/vcan0, or python-can virtual fallback)
        └── BACnet/IP   (loopback simulator + independent client in demo)
```

The HMI never reads or writes protocol endpoints directly. It cannot create a
second Gateway while the service already has one running, and the service does
not reimplement routing, conversions, encoding or decoding.

## Quick start on the development PC

Requirements used by the verified development setup:

* Linux x86_64, Python 3 with the project's `requirements.txt` installed
* Qt 6 Widgets + Network development packages
* CMake, Ninja, a C++17 compiler
* `socat` for the Modbus PTY pair
* Optional: a SocketCAN `vcan0` interface (`sudo modprobe vcan`,
  `sudo ip link add dev vcan0 type vcan`, `sudo ip link set up vcan0`)

If SocketCAN is unavailable, the service falls back to `python-can virtual`
and says so in the UI and service log.

```bash
./hmi/run_dev.sh
```

The script:

1. builds the Qt app when the binary is missing or sources are newer,
2. starts `python -m hmi.service.server --autostart`,
3. waits for `/api/snapshot` to report a running gateway,
4. launches the Qt app, and
5. stops the service when the app exits.

Useful overrides:

```bash
CAN_TRANSPORT=socketcan CAN_INTERFACE=vcan0 ./hmi/run_dev.sh
CAN_TRANSPORT=virtual ./hmi/run_dev.sh
HMI_PORT=8877 QT_SCALE_FACTOR=1 ./hmi/run_dev.sh
./hmi/run_dev.sh --fullscreen
./hmi/run_dev.sh --page route --route r5_bidirectional_modbus_can
```

The Qt app supports `--api URL`, `--fullscreen`, `--page overview|events|route`,
`--route ID`, plus development-only `--screenshot FILE` and
`--screenshot-delay MS`.

The service log is written to `logs/hmi-service.log`.

## What the demo does

The demo builds the six approved routes from `hmi/service/demo.py`:

| Route | Direction | Demo source control |
| --- | --- | --- |
| R1 | BACnet/IP → Modbus RTU | Simulated BACnet AI1 |
| R6 | Modbus RTU → BACnet/IP | Modbus HR2 |
| R2 | Modbus RTU → CAN | Modbus HR1 |
| R5 | Modbus ↔ CAN (bidirectional) | Modbus HR5 and CAN 0x200 |
| R3 | CAN → BACnet/IP | CAN 0x102 |
| R7 | BACnet/IP → CAN | Simulated BACnet AI2 |

The service reuses the audit harness simulators (`ControlledModbusSlave`,
`ControlledBACnetSimulator`) and an independent CAN/BACnet peer. Source
changes go through the real protocol transports:

* BACnet analog-input changes use the simulator sensor setter, then the
  Gateway reads them over real BACnet/IP.
* Modbus changes use the production `ModbusAdapter.write()`.
* CAN changes are emitted by an independent CAN peer using the production
  encoder.
* BACnet analog-value changes use the independent BACnet client.

The demo seeds deterministic values and, after the engine starts, performs a
real R5 Modbus HR5 transfer so the bidirectional route is exercised rather
than merely displayed.

The HMI only offers controls for real sources. A one-way route's destination
is not presented as a source control. R5 offers its Modbus source and its CAN
destination, which is the CAN side of the bidirectional route.

**Important:** the demo uses fixed loopback BACnet ports 47808/47809/47810 and
the Modbus PTY links in `/tmp/gateway-hmi`. Do not run
`audit/run_route_demo.sh` at the same time as the HMI demo.

## Verification semantics

The UI distinguishes four different facts:

1. the source value was observed by the real engine,
2. a forward was attempted,
3. the destination write completed,
4. an independent destination readback matched the forwarded value.

A source change or a write attempt never produces `VERIFIED`. The status
badges are:

| Badge | Meaning |
| --- | --- |
| `OBSERVED` | The engine has seen a source value but no forward was recorded. |
| `PENDING` | A successful forward exists; the latest independent readback is older than it. |
| `UNVERIFIED` | A successful forward exists but no independent readback is available. |
| `VERIFIED` | An independent readback newer than the successful forward matches it. |
| `MISMATCH` | The independent readback does not match the forwarded value. |
| `FAILED` | The latest write attempt failed. |
| `IDLE` | Nothing observed yet. |

Demo readbacks are independent:

* Modbus: production `ModbusAdapter.read()` in a separate transaction, plus
  the controlled slave's raw register bank.
* BACnet: `IndependentBACnetClient`.
* CAN: an independent peer bus, decoded with the production
  `CANAdapter.decode_frame()`.

In live mode the available readbacks use the production adapters, so they are
real reads but **not independent**. Live routes therefore cannot show
`VERIFIED` in this service; they show `UNVERIFIED` with the readback source
stated in the route detail page.

When the engine has not observed the destination side directly (normal for a
one-way route), the destination box shows the independent readback value and
labels it `readback` instead of pretending it is an engine observation.

## Transport labels

The UI and service use explicit labels:

| Actual transport | Label shown |
| --- | --- |
| SocketCAN on `vcan0` | `SocketCAN/vcan0` / "real vcan integration" |
| SocketCAN on a real interface | `Physical CAN` / "hardware not independently verified" |
| `python-can` virtual bus | `python-can virtual` / "fallback; SocketCAN/vcan NOT tested" |
| Demo Modbus | `Simulated PTY` / "no physical PLC" |
| Demo BACnet | `Simulated loopback` |

A virtual bus is never presented as physical CAN validation. A real CAN
interface is not claimed as validated merely because the interface exists.

## Service API

The service binds to `127.0.0.1` by default and serves JSON over HTTP.

```text
GET  /api/health
GET  /api/snapshot?events=60
GET  /api/routes
POST /api/runtime/start
POST /api/runtime/stop
POST /api/source       {"route_id":"r1_bacnet_temp_to_modbus",
                        "side":"source","value":30.0}
```

`side` may be `source` or `destination`, but only sides advertised in the
route's `controls` array are writable. Bounds and step values come from the
configured datatype/scale.

Service CLI:

```bash
.venv/bin/python -B -m hmi.service.server --help
.venv/bin/python -B -m hmi.service.server --mode demo --autostart
.venv/bin/python -B -m hmi.service.server --mode live --config config/gateway.yaml
```

Options: `--host`, `--port`, `--mode demo|live`, `--config`, `--can-transport
auto|socketcan|virtual`, `--can-interface`, `--autostart`, `--log-level`.

## Board deployment (STM32MP135F-DK)

### Verified

On the development PC (x86_64, Python 3.14, Qt 6.12.1) the following are
verified:

* the six-route demo passes the integration audit with real SocketCAN/vcan0,
* the HMI service starts, serves snapshots, controls demo sources, and
  verifies independent readbacks,
* the Qt Widgets app builds and renders the overview, route detail and events
  pages at 480 × 272.

### Not yet verified

The STM32MP135F-DK was not connected during development, so none of the
following is verified:

* the board's Python version and installed modules,
* Qt 6 Widgets/Wayland runtime availability,
* Weston output and touchscreen calibration,
* memory/CPU use on the Cortex-A7,
* cross-compilation with the OpenSTLinux SDK,
* physical CAN or real PLC/BACnet device behaviour.

Do not describe these as verified until the probe output and an on-board run
show evidence.

### Step 1: probe the board (read-only)

Copy the repository to the board and run:

```bash
./hmi/board_probe.sh 2>&1 | tee /tmp/gateway-hmi-board-probe.txt
```

The probe installs nothing and changes no services. It records architecture,
Python, Qt packages, QPA plugins, Weston/Wayland, input devices, CAN
interfaces, memory and any conflicting Gateway/HMI processes.

### Step 2: install runtime prerequisites (assumed packages)

The exact OpenSTLinux package names depend on the image. Likely needs:

* Python 3 and the modules in `requirements.txt`
* `socat` for the demo only
* Qt 6 Widgets, Qt 6 Network, and the Wayland QPA plugin
* CMake, Ninja and a C++17 compiler (build on target), or the OpenSTLinux SDK

Treat this list as a starting point, not a verified package set.

### Step 3: build and run on the board

Native build on the board:

```bash
cmake -S hmi/qt -B hmi/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build hmi/build
```

Cross-compile from the PC with the OpenSTLinux SDK (paths are SDK-provided and
unverified here):

```bash
source /opt/st/environment-setup-*
cmake -S hmi/qt -B hmi/build-arm -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_TOOLCHAIN_FILE="$OECORE_NATIVE_SYSROOT/usr/share/cmake/OEToolchainConfig.cmake"
cmake --build hmi/build-arm
```

Then run the service and app on the board:

```bash
CAN_TRANSPORT=socketcan CAN_INTERFACE=can0 ./hmi/run_dev.sh
# or start them separately:
.venv/bin/python -B -m hmi.service.server --mode demo --autostart \
  --can-transport socketcan --can-interface can0
QT_QPA_PLATFORM=wayland hmi/build/gateway-hmi --fullscreen \
  --api http://127.0.0.1:8765
```

For a one-command target launch, make sure the app binary and Python service
are both available and set `QT_SCALE_FACTOR=1` (the UI is already sized for
480 × 272).

### Step 4: record evidence

Keep the probe output and note which claims the run actually demonstrates.
A line such as "Qt6Core found" proves the package exists, not that the app
renders or that the touchscreen works.

## Limitations

* The service cannot attach to an already-running external `gateway.py`
  process without modifying protected production code. It must own the
  configured buses itself. Do not run `gateway.py` and the service against the
  same buses simultaneously.
* The demo cannot run concurrently with `audit/run_route_demo.sh` because both
  use the same fixed BACnet loopback ports.
* Live-mode readbacks are production reads and are not independent, so live
  routes cannot display `VERIFIED`.
* Physical CAN, physical Modbus and real BACnet device behaviour are not
  claimed as validated.
* Target compatibility and touchscreen behaviour remain unverified until the
  board is available.

## Tests

```bash
# HMI service unit tests
.venv/bin/python -m unittest tests.test_hmi_service -v

# Existing project test suite
.venv/bin/python -m unittest discover -s tests -v

# Canonical six-route audit demo (independent of the HMI)
cd audit && ./run_route_demo.sh
```

The HMI tests cover event parsing, snapshot verification rules, transport
labels, route/control metadata, and single-Gateway lifecycle/conflict
behaviour with fake factories.

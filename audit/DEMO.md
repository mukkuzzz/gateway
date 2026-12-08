# Route Demo

One-command demonstration of the existing gateway route functionality across all
six directed protocol combinations:

- BACnet/IP → Modbus RTU
- Modbus RTU → BACnet/IP
- Modbus RTU → CAN
- CAN → Modbus RTU
- CAN → BACnet/IP
- BACnet/IP → CAN

The demo reuses `audit/harness/route_integration_audit.py` and its existing
Modbus, BACnet/IP, and CAN simulators. It does not modify production code or
`config/gateway.yaml`.

## Prerequisites

- Project dependencies installed in `.venv` (or available to `python3`).
- `socat` installed.
- Optional: a working SocketCAN interface named `vcan0`.

If you have root access and want to exercise the real SocketCAN path:

```bash
sudo modprobe vcan
sudo ip link add dev vcan0 type vcan
sudo ip link set up vcan0
```

If `vcan0` is unavailable, the demo automatically uses the python-can virtual
transport. The selected transport is printed and saved in the evidence files.
The virtual fallback is **not** a SocketCAN/vcan integration test.

## Run

From the repository root:

```bash
./audit/run_route_demo.sh
```

The script uses `.venv/bin/python` when present, otherwise `python3`. It runs the
existing harness with `CAN_TRANSPORT=auto`: SocketCAN when `vcan0` exists,
otherwise the virtual fallback.

## What the demo does

1. Writes a temporary route configuration to
   `/tmp/gateway-audit/route_config.yaml` — production configuration is untouched.
2. Starts the controlled Modbus RTU slave over a socat PTY pair.
3. Starts the controlled BACnet/IP simulator and an independent BACnet client.
4. Opens an independent CAN peer on the selected transport.
5. Starts the production `Gateway` and `RouteEngine` with the temporary config.
6. Applies an initial source value, then changes each source and verifies the
   destination receives the changed value.

Live source changes demonstrated:

| Route | Pairing | Initial → changed source |
|---|---|---|
| R1 | BACnet → Modbus | AI1 `25.5` → `30.25` |
| R6 | Modbus → BACnet | HR2 raw `2534` → `6789` |
| R2 | Modbus → CAN | HR1 `1234` → `4321` |
| R5 | CAN → Modbus | CAN `0x200` `500` → `800` |
| R3 | CAN → BACnet | CAN `0x102` `900` → `1200` |
| R7 | BACnet → CAN | AI2 `12.75` → `14.25` |

The final changed-value demonstration prints a block per route with the source,
conversion, expected destination, independent actual readback, and status:

```text
SIX-ROUTE LIVE VALUE-CHANGE DEMO

R1  BACnet -> Modbus  PASS
  Source:               BACnet AI1 = 30.25
  Conversion:           real -> uint16, destination scale 100
  Expected destination: HR3 raw = 3025
  Actual readback:      HR3 raw = 3025.0

...

CAN transport: SocketCAN/vcan0 (real vcan integration)
```

A successful run ends with:

```text
SUMMARY: 40 passed, 0 failed, 40 total
```

and all six matrix rows report `PASS`.

## Evidence

Each run writes:

- `audit/evidence/11_routes_console.log` — full console output.
- `audit/evidence/11_routes_results.json` — every individual check.
- `audit/evidence/11_routes_matrix.json` — six-route matrix, including the CAN
  transport label and whether SocketCAN was tested.

These are overwritten on each run. The demo does not modify production evidence
outside the route-verification files.

## Scope

No production adapters, route engine, or `config/gateway.yaml` changes are made.
No changes are committed.

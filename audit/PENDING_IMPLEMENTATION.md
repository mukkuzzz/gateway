# Pending Implementation

Things the project documentation, configuration schema, or README imply but that
the current runtime does not actually do. These are **feature gaps**, not bugs in
working code. Each maps to a defect or recommendation in `BUGS_AND_RISKS.md`.

---

## 1. Monitoring and Health

| Declared capability | Source | Status |
|---|---|---|
| `monitoring.health_check_interval_ms` | `config/gateway.yaml`, validator | **NOT IMPLEMENTED** — no consumer |
| `monitoring.stale_after_ms` | `config/gateway.yaml`, validator | **NOT IMPLEMENTED** — no stale tracking |
| `monitoring.reconnect_interval_ms` | `config/gateway.yaml`, validator | **NOT IMPLEMENTED** — no auto reconnect |
| Connection status monitoring | README "Reliability and Monitoring" | **PARTIALLY IMPLEMENTED** — adapters expose `is_connected`, but nothing aggregates or acts on it |
| Stale communication detection | README | **NOT IMPLEMENTED** |
| Reconnection handling | README | **NOT IMPLEMENTED** — manual only |
| Communication logs / status endpoint | README | **NOT IMPLEMENTED** — no status/metrics surface |

## 2. Logging

| Declared capability | Source | Status |
|---|---|---|
| Log to `logging.file` | `config/gateway.yaml` | **NOT IMPLEMENTED** — console only |
| Configurable level | `config/gateway.yaml` | **NOT IMPLEMENTED** — fixed INFO |
| Rotation via `max_bytes` / `backup_count` | `config/gateway.yaml` | **NOT IMPLEMENTED** |

## 3. Data Types and Conversion

| Declared capability | Source | Status |
|---|---|---|
| Modbus `uint32` / `int32` / `float` / `real` | `SUPPORTED_DATATYPES` in validator | **NOT IMPLEMENTED** — adapter supports `uint8`/`uint16`/`int16` |
| CAN `uint32` / `int32` / `float` / `real` | validator | **NOT IMPLEMENTED** — adapter supports `uint8`/`uint16`/`int16` |
| BACnet `uint32` / `int32` / `float` | validator | **NOT IMPLEMENTED** — adapter supports `real`/`uint8`/`uint16`/`int16` |
| CAN multi-signal frames | validator allows multiple signals per ID | **NOT IMPLEMENTED** — one signal per arbitration ID (writes clobber) |
| CAN `signal.length` semantics | validator accepts `length` | **NOT IMPLEMENTED** — length derived from datatype, field ignored |
| CAN FD | README says "CAN" only | **NOT IMPLEMENTED** |

## 4. Configuration Validation

| Gap | Status |
|---|---|
| Per-protocol datatype allow-lists | **NOT IMPLEMENTED** |
| `NaN`/`infinite` rejection in `require_number` | **NOT IMPLEMENTED** |
| Non-mapping container checks | **NOT IMPLEMENTED** |
| Duplicate destination detection | **NOT IMPLEMENTED** |
| CAN signal length consistency | **NOT IMPLEMENTED** |

## 5. Route Engine

| Capability | Status |
|---|---|
| Retry after destination write failure | **NOT IMPLEMENTED** (B1) |
| Automatic recovery of routes | **NOT IMPLEMENTED** (B2) |
| Explicit conflict policy handling | **PARTIALLY IMPLEMENTED** — `last_received_wins` is the de-facto behaviour, not configurable |
| Initial-value reconciliation for bidirectional routes | **NOT IMPLEMENTED** (B13) |
| Structured degraded/partial startup state | **NOT IMPLEMENTED** (B4) |

## 6. Routes Advertised but Not Verified

README lists all six pairings. Verified end-to-end in this audit:

- BACnet/IP → Modbus RTU ✅
- Modbus RTU → CAN ✅
- CAN → BACnet/IP ✅
- BACnet/IP → Modbus RTU (setpoint) ✅
- Modbus RTU ↔ CAN (bidirectional) ✅

Not independently exercised (generic engine should handle them, but unproven):

- Modbus RTU → BACnet/IP
- BACnet/IP → CAN

## 7. Platform / Deployment

| Item | Status |
|---|---|
| STM32 embedded port | **NOT IMPLEMENTED** — README future work |
| systemd/service packaging | **NOT IMPLEMENTED** |
| Docker/container packaging | **NOT IMPLEMENTED** |
| Config hot-reload | **NOT IMPLEMENTED** |
| Authentication / access control | **NOT IMPLEMENTED** (gateway has no external API/UI) |
| Persistent data store / historian | **NOT IMPLEMENTED** |

## 8. Testing Gaps

| Item | Status |
|---|---|
| Real RS-485 hardware test | **NOT TESTED** |
| Real CAN controller / bus-off / termination test | **NOT TESTED** |
| Real routed BACnet network / BBMD / firewall | **NOT TESTED** |
| 24-hour soak | **NOT TESTED** — 30-minute soak only |
| High-load / throughput benchmark | **NOT TESTED** |
| Long-running memory-leak profiling | **PARTIAL** — 30-minute RSS sampling only |
| Cross-platform (Windows/macOS) | **NOT TESTED** — Linux-only by design (SocketCAN) |

## 9. Legacy / Unused Code

- `config_validator_v01.py` — legacy v0.1 validator, not imported by the runtime.
- `point_table.py` — v0.1 point-table concept, not used by the route-based engine.
- `sim/` scripts are development simulators; only some are used by the new audit
  harnesses.

These are not defects, but they add confusion and should be removed or clearly
marked legacy in a later cleanup.

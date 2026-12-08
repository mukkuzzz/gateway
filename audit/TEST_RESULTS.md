# Test Results

All commands were run from `/home/mukkuzzz/gateway` using the project virtual
environment (`.venv`). Production files were not modified; temporary configs live
under `/tmp/gateway-audit/`. Raw logs and machine-readable results are under
`audit/evidence/`.

- **Python:** 3.14.10
- **Kernel:** Linux `arch 7.3.6-arch1-1`
- **HEAD:** `63d49e04b79dffcb01aad18d61735d45d720e5b9`
- **Audit timestamp:** 2026-12-04

---

## 1. Static and Dependency Checks

| Check | Command | Result | Evidence |
|---|---|---|---|
| Unit tests | `.venv/bin/python -m unittest discover -s tests -v` | **60 passed, 0 failed** — `Ran 60 tests in 0.207s`, `OK`, exit 0 | `evidence/01_unit_tests.log` |
| Compilation | `.venv/bin/python -m compileall .` | **PASS**, exit 0 | `evidence/02_compile.log` |
| Dependency integrity | `.venv/bin/pip check` | **PASS** — "No broken requirements found." | `evidence/03_dependencies.log` |
| Dependency imports | `import yaml, pymodbus, can, bacpypes3, serial` | **PASS** — `imports ok` | `evidence/03_dependencies.log` |

Installed versions: `bacpypes3==0.1.0`, `pymodbus==3.16.2`, `python-can==4.6.1`,
`pyserial==3.5`, `PyYAML==6.0.4`, `typing_extensions==4.16.0`, `wrapt==1.17.3`.

> Note: the existing unit suite is largely mock-based. The transport and route
> audits below are the meaningful behavioural evidence.

---

## 2. Bundled Configuration Validation

| Config | Result | Evidence |
|---|---|---|
| `config/gateway.yaml` | **VALID** | `evidence/04_config_validation.log` |
| `config/gateway.test.yaml` | **VALID** | `evidence/04_config_validation.log` |
| `config/gateway.integration.yaml` | **VALID** | `evidence/04_config_validation.log` |

### Independent validator audit — 27 cases

Result: **19 behaved as expected, 8 gap cases** across **6 distinct defect classes**
(`GAPS-FOUND`).

Cases that behaved correctly include: missing sections, unknown protocol, unknown
device, same-protocol route, read-only destination, non-writable bidirectional
source, invalid CAN ID/payload, CAN signal overflow, invalid BACnet object type,
zero/non-numeric scale, missing log level, zero stale interval.

Gap cases (details in `BUGS_AND_RISKS.md`):

| # | Case | Observed |
|---|---|---|
| 1 | `NaN` scale | accepted |
| 2 | `infinity` scale | accepted |
| 3 | Modbus `uint32` (adapter unsupported) | accepted |
| 4 | Modbus `float` (adapter unsupported) | accepted |
| 5 | CAN `signal.length` inconsistent with datatype | accepted |
| 6 | Duplicate destination mapping across routes | accepted |
| 7 | `routes` is a list | uncaught `AttributeError` |
| 8 | `connections` is a list | uncaught `AttributeError` |

Grouped into six defect classes: non-finite numbers (1–2), unsupported datatypes
(3–4), CAN length semantics (5), duplicate destinations (6), and non-mapping
containers (7–8, same root cause).

---

## 3. Real Protocol Adapter Audits

### 3.1 Modbus RTU — **25/25 PASS**

Real `pymodbus` RTU client over a `socat`-created PTY pair (`/tmp/modbus-sim` ↔
`/tmp/modbus-gateway`) with a controlled, inspectable register bank. Covered:
connect, holding/input register reads, writes with read-back verification,
scale/offset conversion, datatype handling, timeout (~4.01 s), serial-drop
detection, manual reconnect, and link restore.

- Console: `evidence/05_modbus_rtu_console.log`
- JSON: `evidence/05_modbus_rtu_results.json` → `25 passed, 0 failed, 25 total`

### 3.2 BACnet/IP — **23/23 PASS**

Real `bacpypes3` application over loopback UDP against a controlled BACnet
simulator, with a second independent BACnet client for verification. Covered:
AI1–AI3 reads, AV1 writes with read-back, independent value checks, request
timeout, simulator loss detection, reconnect, and clean event-loop shutdown.

- Console: `evidence/06_bacnet_console.log` (clean rerun; no traceback)
- JSON: `evidence/06_bacnet_results.json` → `23 passed, 0 failed, 23 total`

### 3.3 CAN / SocketCAN — **33/34 PASS (1 failure)**

Real Linux SocketCAN on `vcan0` using `python-can`, with an independent peer bus.
Covered: connect, standard/extended IDs, frame format, byte order, signed/unsigned
decoding, scale/offset, range rejection, non-representable value rejection, receive
timeout, reconnect, and shutdown.

**Failure:**

| Test | Expected | Actual |
|---|---|---|
| `connection marked down after transmission failure` | `connected=False` | `connected=True` |

The harness shut down the adapter's underlying bus and then wrote. The write raised
`ValueError: file descriptor cannot be a negative integer (-1)`, which is not caught
by `CANAdapter._handle_connection_error` (it only handles `can.CanError`/`OSError`),
so the adapter still reported connected. See `BUGS_AND_RISKS.md` **B6**.

Also confirmed in this audit: writing two signals to the same arbitration ID
clobbers the earlier bytes (`multi-signal frame clobbering confirmed`). See **B5**.

- Console: `evidence/07_can_console.log`
- JSON: `evidence/07_can_results.json` → `33 passed, 1 failed, 34 total`

---

## 4. End-to-End Route Integration — **29/29 PASS**

Production `Gateway`/`RouteEngine` with all three real adapters and five routes:

- R1: BACnet AI1 → Modbus HR3 (scale ×100)
- R2: Modbus HR1 → CAN `0x101`
- R3: CAN `0x102` → BACnet AV2
- R4: BACnet AV1 → Modbus HR4 (scale ×10)
- R5: bidirectional Modbus HR5 ↔ CAN `0x200`

Each route was tested at an initial value and after a changed value, then verified
at the destination by an **independent** Modbus client or BACnet client (not the
gateway's own log). R5 also verified echo stability (no oscillation) and reverse
direction.

- Console: `evidence/11_routes_console.log`
- JSON: `evidence/11_routes_results.json` → `29 passed, 0 failed, 29 total`

> Audit-integrity note: the first route run had R3 and R5 failing. Root cause was
> the audit harness encoding a 16-bit signal as an 8-byte integer, not a
> production defect. The harness was corrected to emit a 2-byte big-endian signal
> padded to 8 bytes (`can_u16`), after which all routes passed and were independently
> confirmed. The erroneous run is retained in `evidence/12_can_route_diagnostic.log`
> for traceability.

---

## 5. Fault Injection — **32/32 PASS**

Faults were injected without modifying production code. "PASS" means the observed
behaviour matched the assertion; several assertions deliberately confirm a known
defect (marked below).

| Fault | Observed | Assertion |
|---|---|---|
| F1 destination write failure | 1 write-failure event; destination unchanged | PASS |
| F1 unchanged bad value not retried | exactly 1 failure event | PASS (confirms **B1**) |
| F1 other routes continue | R2/R3/R4 continue; recovery on changed source | PASS |
| F2 BACnet peer loss | connection marked down; other routes continue | PASS |
| F2 automatic reconnect | absent; remains down until manual `connect` | PASS (confirms **B2**) |
| F2 manual reconnect | route resumes (HR3=2750) | PASS |
| F3 Modbus serial peer loss | connection marked down; R3 continues | PASS |
| F3 automatic reconnect | absent; manual reconnect works, route resumes | PASS (confirms **B2**) |
| F4 shutdown under active traffic | stopped in 0.15 s; no worker threads alive | PASS |
| F5 partial startup | engine reports running with CAN down | PASS (confirms **B4**) |

- Console: `evidence/13_fault_console.log`
- JSON: `evidence/13_fault_results.json` → `32 passed, 0 failed, 32 total`

---

## 6. Controlled Soak — **11/12 PASS** (1 harness-assertion failure)

Controlled 30-minute soak over real Modbus RTU (socat PTY), real BACnet/IP
(loopback), and real SocketCAN (`vcan0`) with four concurrent routes (R1–R4).
Sources were changed every ~2 s; all four destinations were independently verified
each cycle. One non-representable BACnet value was injected at midpoint to confirm
fault detection and recovery.

- Harness: `audit/harness/soak_audit.py`
- Console: `evidence/14_soak_console.log`
- JSON: `evidence/14_soak_results.json`, `evidence/14_soak_samples.jsonl` (300 samples)

| Metric | Value |
|---|---|
| Target / actual duration | 1800 s / **1801.2 s** |
| Route cycles | **899** |
| Successful cycles | **899 (100%)** |
| Failed cycles | **0** |
| Avg / p95 / max route latency | **254.5 ms / 257.2 ms / 271.0 ms** |
| RSS (min–max) | **50,984–51,344 KB** (stable) |
| Threads (max) | **10** (stable) |
| FDs (max) | **35** (stable) |
| Error events | **1** (injected only) |
| Final destinations (independent reads) | HR3=2399, HR4=299, AV2=1889.0, CAN0x101=15283 |
| Shutdown | **0.01 s**, no alive worker threads |

**Injected-failure detail (transparent):** At ~904 s the harness set AI1 to
`25.555` (not representable at scale 100). The gateway logged exactly one
`Write failed: route=r1 destination=destination` (`ValueError: ... cannot be
represented with scale 100`). The very next cycle used a representable value and
succeeded; all subsequent cycles succeeded (`899/899`, 0 failures).

The harness recorded `soak injected write failure` as **FAIL** because its own
before/after counter check sampled `errors_before` after the failure had already
been counted (`errors_before=1 errors_after=1`). This is a **harness assertion
bug**, not a gateway failure: the error did occur at the injection point, only
once, and recovery was immediate. The `soak error events` and
`soak injected-failure recovery` checks both passed.

**24-hour soak:** **NOT TESTED** (only 30 minutes executed). Recommended before any
unattended deployment.

> The single soak FAIL is from `audit/harness/soak_audit.py`'s injection counter
> (`errors_before` sampled after the injected error). The gateway logged exactly one
> write failure at injection and then forwarded every subsequent cycle successfully.

---

## 7. Result Roll-Up

| Suite | Passed | Failed | Total |
|---|---:|---:|---:|
| Unit tests | 60 | 0 | 60 |
| Modbus RTU adapter | 25 | 0 | 25 |
| BACnet/IP adapter | 23 | 0 | 23 |
| CAN adapter | 33 | 1 | 34 |
| Route integration | 29 | 0 | 29 |
| Fault injection | 32 | 0 | 32 |
| Config-validation audit | 19 | 8 | 27 |
| Controlled soak | 11 | 1 | 12 |
| **Total (including soak)** | **232** | **10** | **242** |

The 10 "failures" are: 1 CAN error-state defect, 8 config-validation gap cases,
and 1 soak harness assertion bug. All are documented; none are hidden, and none
indicate a failed cross-protocol route.

# Project Status — Multi-Protocol Industrial Gateway

- **Audit date:** 2026-12-04
- **Repository HEAD:** `63d49e04b79dffcb01aad18d61735d45d720e5b9`
- **Working tree at audit start:** clean except `?? audit/`
- **Auditor scope:** independent verification; no production code or configuration modified
- **Overall verdict:** **PARTIALLY WORKING**
- **Production-ready:** **No** — functionally demonstrated, but monitoring/recovery and hardening gaps remain

---

## 1. Executive Summary

The gateway's core route engine is real and works. All four required cross-protocol
routes were exercised end-to-end over real protocol stacks and independently verified
at the destination:

| Required route | Verdict |
|---|---|
| BACnet/IP temperature → Modbus RTU register | **WORKING** |
| Modbus RTU pressure register → CAN signal | **WORKING** |
| CAN motor speed → BACnet/IP object | **WORKING** |
| BACnet/IP setpoint → Modbus RTU register | **WORKING** |

A fifth bidirectional Modbus RTU ↔ CAN route was also verified in both directions,
including echo/loop stability. All 29 route-integration checks passed, and the
independent destination reads matched the expected values.

The three protocol adapters are also functional against real protocol
implementations: Modbus RTU over a real serial PTY (`pymodbus`), BACnet/IP over
real UDP loopback (`bacpypes3`), and CAN over real Linux SocketCAN (`vcan0`,
`python-can`). Details and exact pass counts are in `TEST_RESULTS.md` and
`PROTOCOL_STATUS.md`.

However, the product is not operationally complete:

- Health monitoring, stale-data detection, and automatic reconnection are **declared
  in configuration but not implemented**.
- A destination write failure is not retried while the source value stays unchanged.
- Partial startup (one protocol down) is reported as successful.
- CAN transmit errors of type `ValueError` do not mark the connection down.
- Several configuration-validation gaps allow unsupported or dangerous settings.
- Logging configuration (file, level, rotation) is ignored at runtime.

The full defect list with severity and file/line references is in `BUGS_AND_RISKS.md`.

---

## 2. What Was Actually Executed

| Area | Result |
|---|---|
| Unit test suite (`python -m unittest discover -s tests -v`) | **60 passed, 0 failed** |
| Bytecode compilation (`compileall`) | **PASS** (exit 0) |
| Dependency integrity (`pip check`) | **PASS** ("No broken requirements found") |
| Dependency imports | **PASS** (`yaml`, `pymodbus`, `can`, `bacpypes3`, `serial`) |
| Bundled config validation | **PASS** for all 3 shipped configs |
| Independent config-validation audit | **GAPS FOUND** — 19/27 behaved as expected, 8 gap cases across 6 defect classes |
| Real Modbus RTU adapter audit | **25/25 PASS** |
| Real BACnet/IP adapter audit | **23/23 PASS** |
| Real CAN/SocketCAN adapter audit | **33/34 PASS**, 1 failure |
| Route integration (5 routes, independent verification) | **29/29 PASS** |
| Fault injection (write failure, peer loss, shutdown, partial startup) | **32/32 PASS** (tests assert observed defects) |
| Controlled 30-minute soak | **899/899 route cycles PASS**; 11/12 harness checks (1 harness assertion bug); stable resources |

Execution environment: Python 3.14.10, Linux `arch 7.3.6`, `vcan0`/`vcan1` UP.
The serial device is a `socat`-created PTY pair, the BACnet network is loopback
UDP, and CAN is the virtual `vcan0` bus. Protocol stacks and wire formats are real;
the physical media are simulated. This is stated explicitly so the result is not
over-claimed as hardware validation.

---

## 3. Honest Assessment of "Working"

"Working" here means: with a valid config and all peers reachable, values are
decoded, converted, encoded, transmitted, and confirmed at the destination by an
independent client, including scale/offset, multiple value changes, and clean
shutdown.

It does **not** mean the gateway is production-ready. Specifically:

- No automatic recovery after a protocol peer disappears; a human must call
  `adapter.connect(...)` (verified by fault tests).
- No stale-data detection despite `monitoring.stale_after_ms` existing.
- No file/rotation logging despite `logging.file`/`max_bytes`/`backup_count`.
- CAN frames are single-signal per arbitration ID; writing a second signal to the
  same ID zeroes the first.
- Only `uint8`/`uint16`/`int16` are implemented for Modbus and CAN; the validator
  accepts `uint32`/`int32`/`float`/`real` for protocols where the adapter cannot
  handle them.
- Real hardware (RS-485 transceiver, physical CAN controller, routed BACnet
  network) was not available and therefore **NOT TESTED**.

---

## 4. Verdict Summary by Component

| Component | Verdict | Basis |
|---|---|---|
| Modbus RTU adapter | **WORKING** | 25/25 real serial tests |
| BACnet/IP adapter | **WORKING** | 23/23 real UDP tests |
| CAN adapter — normal traffic | **WORKING** | 33/34; all send/receive/decode tests pass |
| CAN adapter — error handling | **PARTIALLY WORKING** | external bus shutdown leaves `connected=True` |
| Route engine — forwarding | **WORKING** | 29/29 route checks |
| Route engine — write-failure retry | **NOT WORKING** | failed write not retried while source unchanged |
| Route engine — partial startup | **PARTIALLY WORKING** | starts with a dead protocol and reports success |
| Configuration validation | **PARTIALLY WORKING** | happy paths and many negatives pass; 8 gap cases (6 defect classes) |
| Monitoring / health / stale data | **NOT IMPLEMENTED** | config present, no runtime use |
| Automatic reconnection | **NOT IMPLEMENTED** | manual reconnect only |
| Logging configuration | **NOT IMPLEMENTED** | fixed `basicConfig`, config ignored |
| Bidirectional echo suppression | **WORKING** | R5 stable at 800 after 1 s |
| Physical hardware validation | **NOT TESTED** | no hardware available |
| 30-minute soak | **WORKING** | 899/899 cycles, 0 failures, stable RSS/threads/FDs; 1 harness assertion bug |
| 24-hour soak | **NOT TESTED** | 30-minute soak only |

---

## 5. Bottom Line

The project has moved from a collection of protocol experiments to a genuinely
functional route-based gateway: the hard part — real cross-protocol data movement
with independent destination verification — is demonstrably working. The remaining
work is production hardening (recovery, observability, validation strictness,
multi-signal CAN), not a rewrite of the routing core.

Recommended next actions are in `NEXT_STEPS.md`.

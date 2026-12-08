# Protocol Status

Verdict vocabulary: **WORKING**, **PARTIALLY WORKING**, **NOT WORKING**,
**NOT TESTED**, **NOT IMPLEMENTED**.

Environment: Python 3.14.10, Linux `arch 7.3.6`, `vcan0`/`vcan1` UP. Modbus uses a
real serial PTY pair; BACnet uses real loopback UDP; CAN uses real SocketCAN on a
virtual bus. Protocol codecs and wire formats are real; the physical transports are
simulated (no RS-485 transceiver, CAN controller, or routed building network).

---

## 1. Modbus RTU

**Verdict: WORKING** (protocol adapter) — physical RS-485 hardware **NOT TESTED**

| Attribute | Value |
|---|---|
| Implementation | `adapters/modbus_adapter.py` (`pymodbus` 3.16.2) |
| Test transport | `socat` PTY pair (`/tmp/modbus-sim` ↔ `/tmp/modbus-gateway`) |
| Adapter audit | **25/25 PASS** |
| Supported datatypes | `uint8`, `uint16`, `int16` |
| Register types | holding, input (writes are holding-only) |
| Conversion | engineering = raw / scale + offset; write raw = (value − offset) × scale |
| Write safety | write-then-read-back verification, mismatch raises |

Verified behaviour:

- Reads and writes over real RTU framing and CRC, with an inspectable slave bank.
- Scale and offset conversion in both directions.
- Correct rejection of out-of-range values and non-representable scaled values.
- Read timeout observed at ~4.01 s with configured 1000 ms and 3 retries.
- Serial peer loss detected; connection marked down.
- Manual reconnect restores the link and routing.
- Input-register writes rejected with `PermissionError`.

Limitations / gaps:

- `uint32`, `int32`, `float`, `real` are accepted by the config validator but are
  **NOT IMPLEMENTED** in the adapter (`NotImplementedError` at first use).
- No automatic reconnect after peer loss (see `BUGS_AND_RISKS.md` B2).
- No physical RS-485 test (common-mode, termination, long cable, EMI) — **NOT TESTED**.

---

## 2. BACnet/IP

**Verdict: WORKING** (protocol adapter) — routed production network **NOT TESTED**

| Attribute | Value |
|---|---|
| Implementation | `adapters/bacnet_adapter.py` (`bacpypes3` 0.1.0) |
| Test transport | loopback UDP, controlled simulator + independent client |
| Adapter audit | **23/23 PASS** |
| Supported datatypes | `real`, `uint8`, `uint16`, `int16` |
| Writable objects | `analog-value`, `present-value` (priority 8) |
| Read safety | numeric/finite validation, request timeout |
| Write safety | write then read-back verification |

Verified behaviour:

- AI1–AI3 reads against a controlled simulator.
- AV1 writes with independent read-back confirmation.
- Request timeout and error propagation.
- Simulator loss detected; connection marked down.
- Manual reconnect restores operation; a fresh read succeeds.
- Clean asynchronous event-loop shutdown (thread terminates).

Limitations / gaps:

- `uint32`, `int32`, `float` are accepted by the validator but **NOT IMPLEMENTED**
  in the BACnet adapter.
- No automatic reconnect (B2).
- No BACnet COV subscriptions; all reads are polled.
- No BBMD, foreign-device registration, or multi-hop routing test — **NOT TESTED**.
- Real building network, VLAN, firewall, and latency behaviour — **NOT TESTED**.

---

## 3. CAN (SocketCAN)

**Verdict: PARTIALLY WORKING**

| Attribute | Value |
|---|---|
| Implementation | `adapters/can_adapter.py` (`python-can` 4.6.1) |
| Test transport | Linux SocketCAN `vcan0`, independent peer bus |
| Adapter audit | **33/34 PASS** |
| Supported datatypes | `uint8`, `uint16`, `int16` |
| Frame formats | classic CAN, standard (11-bit) and extended (29-bit) |
| Byte order | big/little endian |
| Conversion | engineering = raw / scale + offset |

Verified behaviour:

- Connect, send, receive, decode for standard and extended IDs.
- Signed/unsigned decoding, both byte orders, scale/offset.
- Range and representability rejection.
- Receive timeout; peer bus independent of adapter shutdown.
- Reconnect after `close()`.

Failures / limitations:

- **B6 — error-state defect:** an underlying bus shutdown followed by a write
  raises `ValueError`, which is not handled by `_handle_connection_error`, so
  `is_connected()` still returns `True`. Test: `connection marked down after
  transmission failure` → `connected=True` (expected `False`).
- **B5 — single signal per frame:** each write builds a zeroed payload
  (`can_adapter.py:355`), so two signals written to the same arbitration ID at
  different offsets clobber each other. Confirmed by audit
  (`multi-signal frame clobbering confirmed`). Works only if each CAN ID carries
  exactly one writable signal.
- `uint32`, `int32`, `float`, `real` accepted by validator but **NOT IMPLEMENTED**.
- `signal.length` is validated but ignored; the adapter derives the byte length
  from the datatype (B8).
- No CAN FD support.
- Physical CAN bus (bitrate, termination, bus-off, error frames) — **NOT TESTED**.
  Bringing `vcan0` down required privileges not available to the audit
  (`Operation not permitted`), so OS-level link failure was not injected.

---

## 4. Cross-Protocol Summary

| Pair | Direction | Verdict |
|---|---|---|
| BACnet/IP → Modbus RTU | AI → holding register | **WORKING** |
| Modbus RTU → CAN | holding register → CAN signal | **WORKING** |
| CAN → BACnet/IP | CAN signal → analog value | **WORKING** |
| BACnet/IP → Modbus RTU (setpoint) | analog value → holding register | **WORKING** |
| Modbus RTU ↔ CAN | bidirectional with echo suppression | **WORKING** |
| Modbus RTU → BACnet/IP | — | **NOT TESTED** (not in required set) |
| BACnet/IP → CAN | — | **NOT TESTED** (not in required set) |

Only the four required routes plus one bidirectional route were exercised
end-to-end. The README advertises all six pairings; the remaining two pairings are
supported by the same generic engine and adapter calls but were not independently
verified here.

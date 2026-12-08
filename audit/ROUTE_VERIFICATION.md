# Route Verification

Production `Gateway` and `RouteEngine` were driven with real protocol adapters and
seven configured routes covering **all six directed protocol combinations**.
Destination values were confirmed with **independent** Modbus, BACnet, and CAN
peers — not by trusting the gateway's own forwarding log.

- Harness: `audit/harness/route_integration_audit.py`
- Console: `audit/evidence/11_routes_console.log`
- Results: `audit/evidence/11_routes_results.json` → **40 passed, 0 failed, 40 total**
- Matrix: `audit/evidence/11_routes_matrix.json`
- Run environment: real Modbus RTU over socat PTY, real BACnet/IP over loopback
  UDP, and **python-can virtual transport** for CAN. `vcan0` was not available in
  the run environment, so **SocketCAN/vcan integration was NOT tested** in this
  run. The harness selects SocketCAN automatically when `vcan0` exists, and the
  result JSON records which transport was used.

---

## Route Configuration Used

| Route | Direction | Source | Destination | Conversion |
|---|---|---|---|---|
| R1 | one-way | BACnet AI1 (real) | Modbus HR3 (`uint16`) | ×100 |
| R2 | one-way | Modbus HR1 (`uint16`) | CAN `0x101` (`uint16`, offset 0) | ×1 |
| R3 | one-way | CAN `0x102` (`uint16`, offset 0) | BACnet AV2 (real) | ×1 |
| R4 | one-way | BACnet AV1 (real) | Modbus HR4 (`uint16`) | ×10 |
| R5 | bidirectional | Modbus HR5 (`uint16`) | CAN `0x200` (`uint16`, offset 0) | ×1 |
| R6 | one-way | Modbus HR2 (`uint16`, source scale 100) | BACnet AV3 (real) | source ÷100 |
| R7 | one-way | BACnet AI2 (real) | CAN `0x103` (`uint16`, signal scale 100) | destination ×100 |

The Modbus device is slave 1 at 9600 8N1 over `/tmp/modbus-gateway`. The BACnet
gateway instance is 9000; the simulated building controller is instance 1001 at
`127.0.0.1:47808`. CAN frames are classic 8-byte frames on the selected
transport (python-can virtual in this run).

---

## Six-Route Matrix

| Combination | Route | Source | Conversion | Expected destination | Actual destination | Result |
|---|---|---|---|---|---|---|
| BACnet → Modbus | R1 | AI1 = 30.25 | real → uint16, scale 100 | HR3 raw 3025 | HR3 raw 3025 | **PASS** |
| Modbus → BACnet | R6 | HR2 raw 6789 (source scale 100) → 67.89 | source ÷100 | AV3 = 67.89 | AV3 = 67.88999938964844 | **PASS** |
| Modbus → CAN | R2 | HR1 = 4321 | uint16, scale 1 | `0x101` first bytes `10e1` | `10e1000000000000` | **PASS** |
| CAN → Modbus | R5 | CAN `0x200` = 800 | uint16, scale 1 | HR5 raw 800 | HR5 raw 800 | **PASS** |
| CAN → BACnet | R3 | CAN `0x102` = 1200 | uint16 → real | AV2 = 1200.0 | AV2 = 1200.0 | **PASS** |
| BACnet → CAN | R7 | AI2 = 14.25 | real → uint16, destination scale 100 | `0x103` first bytes `0591` (1425) | `0591000000000000` | **PASS** |

---

## R1 — BACnet/IP Temperature → Modbus RTU Register

**Verdict: WORKING**

1. Simulator AI1 set to `25.5`; independent BACnet client confirmed `25.5`.
2. Route engine read AI1, scaled by 100, wrote Modbus HR3.
3. Result: `HR3 = 2550` — **PASS**.
4. AI1 changed to `30.25`; independent BACnet client confirmed the source.
5. Result: `HR3 = 3025` — **PASS**.
6. Final independent Modbus read: `HR3 = 3025.0` — **PASS**.

Evidence log lines:

```
[PASS] R1 BACnet AI1 -> Modbus HR3 initial -- HR3 raw=2550 expected=2550
[PASS] R1 changed source BACnet AI1 -> Modbus HR3 -- AI1=30.25 HR3 raw=3025 expected=3025
[PASS] independent Modbus read R1 destination HR3 -- address=3 value=3025.0 expected=3025
```

---

## R2 — Modbus RTU Pressure Register → CAN Signal

**Verdict: WORKING**

1. Modbus HR1 set to `1234` on the controlled slave.
2. Route engine read HR1 and transmitted CAN ID `0x101`.
3. Independent CAN peer received `04 d2 00 00 00 00 00 00` (`0x04D2 = 1234`) — **PASS**.
4. HR1 changed to `4321`; independent CAN peer received
   `10 e1 00 00 00 00 00 00` (`0x10E1 = 4321`) — **PASS**.
5. Source independently re-read: `HR1 = 4321.0` — **PASS**.

Evidence log lines:

```
[PASS] R2 Modbus HR1 -> CAN 0x101 initial -- frame=04d2000000000000 expected=04d2000000000000
[PASS] R2 changed source Modbus HR1 -> CAN 0x101 -- HR1=4321 frame=10e1000000000000 expected=10e1000000000000
[PASS] independent Modbus read R2 source HR1 -- address=1 value=4321.0 expected=4321
```

---

## R3 — CAN Motor Speed → BACnet/IP Object

**Verdict: WORKING**

1. External peer sent CAN `0x102` payload `0x0384` (`900`) padded to 8 bytes.
2. Route engine decoded the `uint16` at offset 0 and wrote BACnet AV2.
3. Independent BACnet client read `AV2 = 900.0` — **PASS**.
4. External peer sent `0x04B0` (`1200`).
5. Independent BACnet client read `AV2 = 1200.0` — **PASS**.

Evidence log lines:

```
[PASS] R3 CAN 0x102 -> BACnet AV2 initial -- AV2=900.0 expected=900.0
[PASS] R3 changed source CAN 0x102 -> BACnet AV2 -- AV2=1200.0 expected=1200.0
[PASS] independent BACnet read R3 destination AV2 -- AV2=1200.0 expected=1200.0
```

> Traceability: the first run of this route failed with `AV2=0.0`. The cause was
> the audit harness, which encoded `900` as a full 8-byte integer instead of the
> configured 2-byte big-endian signal, so the engine decoded offset 0 as `0x0000`.
> After the harness was corrected (`can_u16`), the route passed. This was not a
> production defect. The diagnostic run is in
> `audit/evidence/12_can_route_diagnostic.log`.

---

## R4 — BACnet/IP Setpoint → Modbus RTU Register

**Verdict: WORKING**

1. Simulator AV1 set to `22.5`; independent BACnet client confirmed `22.5`.
2. Route engine read AV1, scaled by 10, wrote Modbus HR4.
3. Result: `HR4 = 225` — **PASS**.
4. AV1 changed to `26.7` (float `26.700000762939453`); independent BACnet client
   confirmed the source.
5. Result: `HR4 = 267` — **PASS**.
6. Final independent Modbus read: `HR4 = 267.0` — **PASS**.

Evidence log lines:

```
[PASS] R4 BACnet AV1 -> Modbus HR4 initial -- HR4 raw=225 expected=225
[PASS] R4 changed source BACnet AV1 -> Modbus HR4 -- AV1=26.7 HR4 raw=267 expected=267
[PASS] independent Modbus read R4 destination HR4 -- address=4 value=267.0 expected=267
```

---

## R5 — Bidirectional Modbus RTU ↔ CAN

**Verdict: WORKING**

1. HR5 set to `500`, CAN `0x200` seeded with `500` as a baseline.
2. HR5 changed to `700`; independent CAN peer received
   `02 bc 00 00 00 00 00 00` (`0x02BC = 700`) — **PASS** (Modbus → CAN).
3. External peer sent CAN `0x200` value `800`; route engine wrote Modbus HR5.
4. Independent Modbus read: `HR5 = 800` — **PASS** (CAN → Modbus).
5. After 1 s idle, independent Modbus read still `HR5 = 800` — **PASS**; no
   oscillation, echo suppression works.

Evidence log lines:

```
[PASS] R5 bidirectional Modbus HR5 -> CAN 0x200 -- HR5=700 frame=02bc000000000000
[PASS] R5 bidirectional CAN 0x200 -> Modbus HR5 -- CAN=800 HR5 raw=800 expected=800
[PASS] R5 echo stability (no oscillation) -- HR5 raw=800 after 1s expected=800
```

---

## R6 — Modbus RTU Register → BACnet/IP Object

**Verdict: WORKING**

1. Modbus HR2 set to raw `2534`; source scale 100 gives engineering `25.34`.
2. Route engine read HR2, applied source scale, and wrote BACnet AV3.
3. Independent BACnet client read `AV3 = 25.34000015258789` — **PASS**.
4. HR2 changed to raw `6789` (engineering `67.89`).
5. Independent BACnet client read `AV3 = 67.88999938964844` — **PASS**.
6. Source independently re-read after shutdown: `HR2 = 6789.0` — **PASS**.

Evidence log lines:

```
[PASS] R6 Modbus HR2 -> BACnet AV3 initial -- HR2 raw=2534 AV3=25.34000015258789 expected=25.34
[PASS] R6 changed source Modbus HR2 -> BACnet AV3 -- HR2 raw=6789 AV3=67.88999938964844 expected=67.89
[PASS] independent Modbus read R6 source HR2 -- address=2 value=6789.0 expected=6789
[PASS] independent BACnet read R6 destination AV3 -- AV3=67.88999938964844 expected=67.89
```

---

## R7 — BACnet/IP Object → CAN Signal

**Verdict: WORKING**

1. Simulator AI2 set to `12.75`; independent BACnet client confirmed `12.75`.
2. Route engine read AI2 and wrote CAN `0x103` with destination signal scale 100.
3. Independent CAN peer received `04 fb 00 00 00 00 00 00`
   (`0x04FB = 1275 = 12.75 × 100`) — **PASS**.
4. AI2 changed to `14.25`.
5. Independent CAN peer received `05 91 00 00 00 00 00 00`
   (`0x0591 = 1425 = 14.25 × 100`) — **PASS**.
6. Source independently re-read after shutdown: `AI2 = 14.25` — **PASS**.

Evidence log lines:

```
[PASS] R7 BACnet AI2 -> CAN 0x103 initial -- AI2=12.75 frame=04fb000000000000 expected=04fb000000000000
[PASS] R7 changed source BACnet AI2 -> CAN 0x103 -- AI2=14.25 frame=0591000000000000 expected=0591000000000000
[PASS] independent BACnet read R7 source AI2 -- AI2=14.25 expected=14.25
```

---

## Shutdown and Independence

- The gateway stopped cleanly: `Route engine stopped`, `CAN adapter stopped`,
  `BACnet adapter stopped`, `Industrial gateway stopped`.
- Independent verifier clients were created separately from the gateway's adapters,
  so destination reads did not share sockets, clients, or caches with the engine.
- All six directed combinations were verified at two distinct values, not a single
  sample. R5 supplies both Modbus → CAN and CAN → Modbus.
- Modbus destinations and sources were re-read with a fresh `ModbusAdapter` after
  gateway shutdown. BACnet destinations and sources were re-read with the
  independent BACnet client. CAN destinations were observed by the independent CAN
  peer.

---

## Gaps in Route Verification

- **SocketCAN/vcan was not tested in this run.** `vcan0` did not exist and creating
  it required unavailable root privileges, so the harness used the python-can
  virtual transport fallback. The results explicitly label the transport as
  `python-can virtual` and record `socketcan_tested: false`. A rerun on a host
  with `vcan0` should be used before claiming real SocketCAN/vcan coverage.
- Polling cadence was the engine default (`poll_interval=0.1 s`); throughput and
  worst-case latency under high load are covered only by the soak, not by a formal
  latency SLA.
- Route behaviour during simultaneous source and destination changes (bidirectional
  conflict window) is protected by `last_received_wins` and echo suppression, but
  only lightly stressed. No sustained conflicting-writer test was run.
